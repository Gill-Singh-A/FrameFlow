import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, query } from "./client";
import type {
  AppSettings,
  CandidatesResponse,
  Card,
  CatalogProvider,
  CatalogSearch,
  Home,
  MediaDetail,
  Page,
  Ready,
  SearchResponse,
  Source,
  TorrentSearchResponse,
  TypeFilter,
} from "./types";

export interface SearchFilters {
  type?: TypeFilter | null;
  genre?: string | null;
  year?: number | null;
  language?: string | null;
}

export const useHome = () =>
  useQuery({
    queryKey: ["home"],
    queryFn: ({ signal }) => api<Home>("/catalog/home", { signal }),
  });

export const useMedia = (id: string) =>
  useQuery({
    queryKey: ["media", id],
    queryFn: ({ signal }) => api<MediaDetail>(`/media/${id}`, { signal }),
  });

export const useBrowse = (filters: { type?: TypeFilter; genre?: string }) =>
  useQuery({
    queryKey: ["browse", filters],
    queryFn: ({ signal }) =>
      api<Page<Card>>(`/media${query({ ...filters, page_size: 100 })}`, { signal }),
  });

export const useMyList = () =>
  useQuery({
    queryKey: ["my-list"],
    queryFn: ({ signal }) => api<Card[]>("/library/my-list", { signal }),
  });

export const useSearch = (q: string, filters: SearchFilters) =>
  useQuery({
    queryKey: ["search", q, filters],
    enabled: q.length > 0,
    // The signal cancels the in-flight request when a newer query replaces it.
    queryFn: ({ signal }) =>
      api<SearchResponse>(`/catalog/search${query({ q, ...filters })}`, { signal }),
    placeholderData: (previous) => previous,
    retry: false,
  });

export const useCandidates = (id: string, q: string, enabled: boolean) =>
  useQuery({
    queryKey: ["candidates", id, q],
    enabled,
    queryFn: ({ signal }) =>
      api<CandidatesResponse>(`/media/${id}/metadata/candidates${query({ q })}`, { signal }),
    retry: false,
  });

export const useSettings = () =>
  useQuery({
    queryKey: ["settings"],
    queryFn: ({ signal }) => api<AppSettings>("/settings", { signal }),
  });

export const useReadiness = () =>
  useQuery({
    queryKey: ["ready"],
    queryFn: ({ signal }) => api<Ready>("/health/ready", { signal }),
    refetchInterval: 30_000,
  });

function useLibraryInvalidation() {
  const client = useQueryClient();
  return () =>
    Promise.all(
      ["home", "browse", "my-list", "media", "search"].map((key) =>
        client.invalidateQueries({ queryKey: [key] }),
      ),
    );
}

export function useAddToLibrary() {
  const invalidate = useLibraryInvalidation();
  return useMutation({
    mutationFn: (body: { provider: string; external_id: string }) =>
      api<{ id: string; created: boolean }>("/media", {
        method: "POST",
        body: JSON.stringify(body),
      }),
    onSuccess: invalidate,
  });
}

export function useToggleMyList() {
  const invalidate = useLibraryInvalidation();
  return useMutation({
    mutationFn: ({ id, inList }: { id: string; inList: boolean }) =>
      api(`/media/${id}/my-list`, {
        method: "POST",
        body: JSON.stringify({ in_list: inList }),
      }),
    onSettled: invalidate,
  });
}

export function useRemoveMedia() {
  const invalidate = useLibraryInvalidation();
  return useMutation({
    mutationFn: (id: string) => api(`/media/${id}`, { method: "DELETE" }),
    onSuccess: invalidate,
  });
}

export function useConfirmMatch(id: string) {
  const invalidate = useLibraryInvalidation();
  return useMutation({
    mutationFn: (body: { provider: string; external_id: string; confidence: number }) =>
      api<MediaDetail>(`/media/${id}/metadata/match`, {
        method: "POST",
        body: JSON.stringify(body),
      }),
    onSuccess: invalidate,
  });
}

export function useUpdateSettings() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: {
      featured_enabled?: boolean;
      next_episode_countdown_seconds?: number;
      auto_source_enabled?: boolean;
    }) => api<AppSettings>("/settings", { method: "PATCH", body: JSON.stringify(body) }),
    onSuccess: (settings) => {
      client.setQueryData(["settings"], settings);
      return client.invalidateQueries({ queryKey: ["home"] });
    },
  });
}

const AUTO_MATCH_WINDOW_MS = 30_000;

/** Polls while the server is working on a source, since that happens in the background. */
function sourcePollInterval(sources: Source[] | undefined): number | false {
  const downloading = sources?.some((source) => source.health.downloading);
  if (downloading) return 3000;
  const busy = sources?.some(
    (source) =>
      source.availability_status === "inspecting" ||
      (source.media_id === null &&
        Date.now() - new Date(source.created_at).getTime() < AUTO_MATCH_WINDOW_MS),
  );
  return busy ? 1500 : false;
}

export const useSources = (mediaId?: string) =>
  useQuery({
    queryKey: ["sources", mediaId ?? "all"],
    queryFn: ({ signal }) =>
      api<Page<Source>>(`/sources${query({ media_id: mediaId, page_size: 100 })}`, { signal }),
    refetchInterval: (state) => sourcePollInterval(state.state.data?.items),
  });

export const useCatalogProviders = () =>
  useQuery({
    queryKey: ["catalog-providers"],
    queryFn: ({ signal }) => api<CatalogProvider[]>("/sources/providers", { signal }),
  });

export const useCatalogSearch = (q: string, enabled: boolean) =>
  useQuery({
    queryKey: ["catalog-search", q],
    enabled: enabled && q.length > 0,
    queryFn: ({ signal }) => api<CatalogSearch>(`/sources/search${query({ q })}`, { signal }),
    retry: false,
  });

export const useSourceCandidates = (id: string, q: string, enabled: boolean) =>
  useQuery({
    queryKey: ["source-candidates", id, q],
    enabled,
    queryFn: ({ signal }) =>
      api<CandidatesResponse>(`/sources/${id}/metadata/candidates${query({ q })}`, { signal }),
    retry: false,
  });

function useSourceInvalidation() {
  const client = useQueryClient();
  return () =>
    Promise.all(
      ["sources", "media", "home", "browse"].map((key) =>
        client.invalidateQueries({ queryKey: [key] }),
      ),
    );
}

export function useImportTorrent() {
  const invalidate = useSourceInvalidation();
  return useMutation({
    mutationFn: ({ file, mediaId }: { file: File; mediaId?: string }) =>
      api<{ id: string; created: boolean }>(
        `/sources/import/torrent${query({ rights_confirmed: "true", media_id: mediaId })}`,
        { method: "POST", body: file },
      ),
    onSuccess: invalidate,
  });
}

export function useImportMagnet() {
  const invalidate = useSourceInvalidation();
  return useMutation({
    mutationFn: ({ uri, mediaId }: { uri: string; mediaId?: string }) =>
      api<{ id: string; created: boolean }>("/sources/import/magnet", {
        method: "POST",
        body: JSON.stringify({ magnet_uri: uri, rights_confirmed: true, media_id: mediaId }),
      }),
    onSuccess: invalidate,
  });
}

export function useImportCatalog() {
  const invalidate = useSourceInvalidation();
  return useMutation({
    mutationFn: (body: { provider_id: string; source_id: string; media_id?: string }) =>
      api<{ id: string; created: boolean }>("/sources/import/catalog", {
        method: "POST",
        body: JSON.stringify(body),
      }),
    onSuccess: invalidate,
  });
}

export function useInspectSource() {
  const invalidate = useSourceInvalidation();
  return useMutation({
    mutationFn: (id: string) => api<Source>(`/sources/${id}/inspect`, { method: "POST" }),
    onSettled: invalidate,
  });
}

export function useSelectFiles(id: string) {
  const invalidate = useSourceInvalidation();
  return useMutation({
    mutationFn: (indices: number[]) =>
      api<Source>(`/sources/${id}/select-files`, {
        method: "POST",
        body: JSON.stringify({ file_indices: indices }),
      }),
    onSuccess: invalidate,
  });
}

export function useAttachSource(id: string) {
  const invalidate = useSourceInvalidation();
  return useMutation({
    mutationFn: (body: { provider: string; external_id: string }) =>
      api<Source>(`/sources/${id}/attach`, { method: "POST", body: JSON.stringify(body) }),
    onSuccess: invalidate,
  });
}

export function useRemoveSource() {
  const invalidate = useSourceInvalidation();
  return useMutation({
    mutationFn: ({ id, deleteData }: { id: string; deleteData: boolean }) =>
      api(`/sources/${id}${query({ delete_data: deleteData ? "true" : null })}`, {
        method: "DELETE",
      }),
    onSuccess: invalidate,
  });
}

export function useStartDownload() {
  const invalidate = useSourceInvalidation();
  return useMutation({
    mutationFn: (id: string) => api<Source>(`/sources/${id}/download`, { method: "POST" }),
    onSettled: invalidate,
  });
}

export function useStopDownload() {
  const invalidate = useSourceInvalidation();
  return useMutation({
    mutationFn: (id: string) => api(`/sources/${id}/download`, { method: "DELETE" }),
    onSettled: invalidate,
  });
}

export const useTorrentSearch = (q: string, category: string | null, enabled: boolean) =>
  useQuery({
    queryKey: ["torrent-search", q, category],
    enabled: enabled && q.length > 0,
    queryFn: ({ signal }) =>
      api<TorrentSearchResponse>(
        `/torrent-search${query({ q, category })}`,
        { signal },
      ),
    retry: false,
  });

export function useAddTorrentResult() {
  const invalidate = useSourceInvalidation();
  return useMutation({
    mutationFn: (body: { info_hash: string; magnet_uri: string; media_id?: string }) =>
      api<{ id: string; created: boolean }>("/torrent-search/add", {
        method: "POST",
        body: JSON.stringify(body),
      }),
    onSuccess: invalidate,
  });
}

export function useAutoSearchSource() {
  const invalidate = useSourceInvalidation();
  return useMutation({
    mutationFn: ({ mediaId, quality }: { mediaId: string; quality?: string }) =>
      api<{ id: string; created: boolean }>(`/torrent-search/auto/${mediaId}`, {
        method: "POST",
        body: JSON.stringify({ quality }),
      }),
    onSuccess: invalidate,
  });
}
