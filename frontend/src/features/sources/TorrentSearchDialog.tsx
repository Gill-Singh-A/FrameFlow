import { ArrowUpDown, Download, LoaderCircle, Search, Sparkles } from "lucide-react";
import { useState } from "react";
import {
  useAddTorrentResult,
  useAutoSearchSource,
  useTorrentSearch,
} from "../../api/hooks";
import type { TorrentSearchResult } from "../../api/types";
import { Button } from "../../components/Button";
import { Modal } from "../../components/Modal";
import { useDebounced } from "../../hooks/useDebounced";

function formatSize(bytes: number): string {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(0)} MB`;
  return `${(bytes / 1024).toFixed(0)} KB`;
}

function ResultRow({
  result,
  mediaId,
  onAdded,
}: {
  result: TorrentSearchResult;
  mediaId?: string;
  onAdded: () => void;
}) {
  const add = useAddTorrentResult();

  return (
    <li className="flex items-start gap-3 rounded-lg bg-raised p-3">
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium leading-snug">{result.name}</p>
        <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-faint">
          <span>{formatSize(result.size_bytes)}</span>
          <span className="text-green-400">↑ {result.seeders}</span>
          <span className="text-red-400">↓ {result.leechers}</span>
          <span>{result.provider_name}</span>
        </div>
      </div>
      <Button
        aria-label={`Add: ${result.name}`}
        className="!px-3 !py-1.5 shrink-0"
        disabled={add.isPending}
        onClick={() =>
          add.mutate(
            {
              info_hash: result.info_hash,
              magnet_uri: result.magnet_uri,
              media_id: mediaId,
            },
            { onSuccess: onAdded },
          )
        }
      >
        {add.isPending ? (
          <LoaderCircle aria-hidden className="size-4 animate-spin" />
        ) : (
          <Download aria-hidden className="size-4" />
        )}
        Add
      </Button>
    </li>
  );
}

type SortKey = "seeders" | "size" | "name";

export function TorrentSearchDialog({
  open,
  onOpenChange,
  mediaId,
  initialQuery,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  mediaId?: string;
  initialQuery?: string;
}) {
  const [text, setText] = useState(initialQuery ?? "");
  const q = useDebounced(text.trim(), 400);
  const [sort, setSort] = useState<SortKey>("seeders");
  const search = useTorrentSearch(q, null, open && q.length > 0);
  const autoSearch = useAutoSearchSource();

  const sorted = [...(search.data?.results ?? [])].sort((a, b) => {
    if (sort === "seeders") return b.seeders - a.seeders;
    if (sort === "size") return b.size_bytes - a.size_bytes;
    return a.name.localeCompare(b.name);
  });

  const close = (next: boolean) => {
    onOpenChange(next);
    if (!next) {
      setText(initialQuery ?? "");
      autoSearch.reset();
    }
  };

  return (
    <Modal
      open={open}
      onOpenChange={close}
      title="Find torrents"
      description="Search torrent indexers for sources. Results are sorted by seeders."
    >
      <div className="flex gap-2">
        <div className="relative flex-1">
          <Search
            aria-hidden
            className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-faint"
          />
          <input
            type="search"
            value={text}
            onChange={(e) => setText(e.target.value)}
            maxLength={200}
            aria-label="Search torrents"
            placeholder="Search for a movie or series…"
            className="w-full rounded-lg bg-raised py-2 pl-9 pr-3 ring-1 ring-line outline-none placeholder:text-faint focus:ring-2 focus:ring-glow"
          />
        </div>
        {mediaId && (
          <Button
            variant="ghost"
            disabled={autoSearch.isPending}
            onClick={() => autoSearch.mutate({ mediaId }, { onSuccess: () => close(false) })}
            title="Auto-find the best torrent for this title"
          >
            {autoSearch.isPending ? (
              <LoaderCircle aria-hidden className="size-4 animate-spin" />
            ) : (
              <Sparkles aria-hidden className="size-4" />
            )}
            Auto
          </Button>
        )}
      </div>

      {autoSearch.isError && (
        <p role="alert" className="text-sm text-danger">
          {autoSearch.error.message}
        </p>
      )}

      {sorted.length > 0 && (
        <div className="flex gap-1 text-xs">
          <span className="text-faint">Sort:</span>
          {(["seeders", "size", "name"] as const).map((key) => (
            <button
              key={key}
              type="button"
              onClick={() => setSort(key)}
              className={`rounded px-2 py-0.5 ${sort === key ? "bg-glow/20 text-glow" : "text-muted hover:text-paper"}`}
            >
              <ArrowUpDown aria-hidden className="mr-0.5 inline size-3" />
              {key}
            </button>
          ))}
        </div>
      )}

      <div className="max-h-[50vh] min-h-32 overflow-y-auto">
        {search.isPending && q && (
          <div className="grid place-items-center py-10" aria-label="Loading">
            <LoaderCircle aria-hidden className="size-6 animate-spin text-glow" />
          </div>
        )}
        {search.isError && (
          <p role="alert" className="text-sm text-danger">
            {search.error.message}
          </p>
        )}
        {search.data && sorted.length === 0 && (
          <p className="py-8 text-center text-sm text-muted">
            No torrents found. Try a different search.
          </p>
        )}
        <ul className="space-y-2">
          {sorted.map((result) => (
            <ResultRow
              key={result.info_hash}
              result={result}
              mediaId={mediaId}
              onAdded={() => close(false)}
            />
          ))}
        </ul>
      </div>

      {search.data && search.data.unavailable.length > 0 && (
        <p className="text-xs text-faint">
          Unavailable: {search.data.unavailable.join(", ")}
        </p>
      )}
    </Modal>
  );
}
