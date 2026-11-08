import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../../api/client";
import type { CacheUsage } from "../../api/types";
import { Button } from "../../components/Button";
import { Modal } from "../../components/Modal";
import { ErrorState } from "../../components/States";
import { bytes } from "../sources/SourceCard";

export function StorageSection() {
  const client = useQueryClient();
  const usage = useQuery({
    queryKey: ["cache"],
    queryFn: ({ signal }) => api<CacheUsage>("/cache", { signal }),
  });
  const [confirming, setConfirming] = useState(false);
  const clear = useMutation({
    mutationFn: (sourceId: string | null) =>
      api<{ freed_bytes: number; skipped_in_use: number }>("/cache/clear", {
        method: "POST",
        body: JSON.stringify(sourceId ? { source_id: sourceId } : {}),
      }),
    onSuccess: () => {
      setConfirming(false);
      return client.invalidateQueries({ queryKey: ["cache"] });
    },
  });

  const data = usage.data;
  const share = data ? Math.min(data.media_bytes / data.limit_bytes, 1) : 0;
  return (
    <section className="rounded-xl bg-surface p-5 ring-1 ring-line" aria-labelledby="storage-title">
      <h2 id="storage-title" className="mb-1 text-lg font-semibold">
        Storage
      </h2>
      <p className="mb-4 text-sm text-muted">
        Downloaded media is a cache: it can always be downloaded again. Above the limit, the titles
        played longest ago are removed first, never one that is playing. Your library, sources,
        progress, and settings are not part of it.
      </p>
      {usage.isPending && <div className="skeleton h-16 rounded-lg" aria-label="Loading" />}
      {usage.isError && <ErrorState error={usage.error} onRetry={() => void usage.refetch()} />}
      {data && (
        <>
          <div className="mb-1 flex justify-between text-sm">
            <span>Downloaded media</span>
            <span>
              {bytes(data.media_bytes)} of {bytes(data.limit_bytes)}
            </span>
          </div>
          <div
            role="meter"
            aria-label="Downloaded media against the cache limit"
            aria-valuemin={0}
            aria-valuemax={data.limit_bytes}
            aria-valuenow={data.media_bytes}
            className="h-2 overflow-hidden rounded bg-raised"
          >
            <div className="h-full bg-glow" style={{ width: `${share * 100}%` }} />
          </div>
          <dl className="mt-3 grid grid-cols-2 gap-1 text-xs text-muted sm:grid-cols-3">
            <dt>Conversion segments</dt>
            <dd className="sm:col-span-2">{bytes(data.conversion_bytes)}</dd>
            <dt>Artwork</dt>
            <dd className="sm:col-span-2">{bytes(data.artwork_bytes)}</dd>
            <dt>Backups</dt>
            <dd className="sm:col-span-2">{bytes(data.backup_bytes)}</dd>
          </dl>
          <ul className="mt-4 divide-y divide-line text-sm">
            {data.sources.map((source) => (
              <li key={source.source_id} className="flex items-center gap-3 py-2">
                <span className="min-w-0 flex-1">
                  <span className="block truncate">
                    {source.title ?? source.name ?? "Removed source (data kept)"}
                  </span>
                  <span className="block truncate text-xs text-faint">
                    {bytes(source.bytes)} · last played{" "}
                    {new Date(source.last_used).toLocaleDateString()}
                    {source.name && source.title ? ` · ${source.name}` : ""}
                  </span>
                </span>
                {source.active ? (
                  <span className="text-xs text-faint">In use</span>
                ) : (
                  <Button
                    variant="ghost"
                    aria-label={`Clear downloaded data for ${source.title ?? source.name ?? "removed source"}`}
                    onClick={() => clear.mutate(source.source_id)}
                  >
                    Clear
                  </Button>
                )}
              </li>
            ))}
          </ul>
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <Button
              variant="danger"
              disabled={data.media_bytes === 0}
              onClick={() => setConfirming(true)}
            >
              Clear all downloaded media
            </Button>
            {clear.data && (
              <span role="status" className="text-sm text-muted">
                Freed {bytes(clear.data.freed_bytes)}
                {clear.data.skipped_in_use > 0
                  ? `; ${clear.data.skipped_in_use} in use ${clear.data.skipped_in_use === 1 ? "was" : "were"} kept`
                  : ""}
                .
              </span>
            )}
          </div>
        </>
      )}
      <Modal
        open={confirming}
        onOpenChange={setConfirming}
        title="Clear all downloaded media?"
        description="Everything not playing right now is deleted from disk. Titles, sources, watch progress, and settings stay; watching again downloads the media again."
      >
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={() => setConfirming(false)}>
            Keep it
          </Button>
          <Button variant="danger" onClick={() => clear.mutate(null)} disabled={clear.isPending}>
            Clear media
          </Button>
        </div>
      </Modal>
    </section>
  );
}
