import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, query } from "./client";
import type {
  AppSettings,
  CandidatesResponse,
  Card,
  Home,
  MediaDetail,
  Page,
  Ready,
  SearchResponse,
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
    mutationFn: (body: { featured_enabled: boolean }) =>
      api<AppSettings>("/settings", { method: "PATCH", body: JSON.stringify(body) }),
    onSuccess: (settings) => {
      client.setQueryData(["settings"], settings);
      return client.invalidateQueries({ queryKey: ["home"] });
    },
  });
}
