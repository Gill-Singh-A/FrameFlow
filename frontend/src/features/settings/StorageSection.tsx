import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { useState } from "react";
import { api } from "../../api/client";
import type { CacheUsage } from "../../api/types";
import { Button } from "../../components/Button";
import { Modal } from "../../components/Modal";
import { ErrorState } from "../../components/States";
import { bytes } from "../sources/SourceCard";

const GIB = 1024 ** 3;

function gib(value: number): string {
  return String(Math.round((value / GIB) * 10) / 10);
}

function LimitForm({ usage }: { usage: CacheUsage }) {
  const client = useQueryClient();
  const [value, setValue] = useState(gib(usage.limit_bytes));
  const save = useMutation({
    mutationFn: (limit: number | null) =>
      api<CacheUsage>("/cache/limit", {
        method: "PUT",
        body: JSON.stringify({ limit_gib: limit }),
      }),
    onSuccess: (next) => {
      client.setQueryData(["cache"], next);
      setValue(gib(next.limit_bytes));
    },
  });
  const wanted = Number(value);
  const valid = value.trim() !== "" && Number.isFinite(wanted) && wanted >= 1;
  const unchanged = valid && Math.abs(wanted * GIB - usage.limit_bytes) < GIB / 20;

  return (
    <form
      className="mt-5 space-y-2"
      onSubmit={(event) => {
        event.preventDefault();
        if (valid && !unchanged) save.mutate(wanted);
      }}
    >
      <label className="flex flex-wrap items-center gap-2 text-sm">
        <span className="font-medium">Keep up to</span>
        <input
          type="number"
          inputMode="decimal"
          min={1}
          step={0.5}
          aria-label="Cache limit in GB"
          value={value}
          onChange={(event) => setValue(event.target.value)}
          className="w-24 rounded bg-raised px-2 py-1 ring-1 ring-line outline-none focus-visible:ring-glow"
        />
        <span>GB of downloaded media</span>
        <Button type="submit" disabled={!valid || unchanged || save.isPending}>
          Save limit
        </Button>
        {!usage.limit_is_default && (
          <Button variant="ghost" disabled={save.isPending} onClick={() => save.mutate(null)}>
            Use default ({bytes(usage.default_limit_bytes)})
          </Button>
        )}
      </label>
      <p className="text-xs text-faint">
        Lowering the limit removes the titles played longest ago straight away. Anything playing or
        downloading is kept.
      </p>
      {save.isError && (
        <p role="alert" className="text-sm text-danger">
          {save.error.message}
        </p>
      )}
    </form>
  );
}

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
      return Promise.all(
        ["cache", "sources"].map((key) => client.invalidateQueries({ queryKey: [key] })),
      );
    },
  });

  const data = usage.data;
  const share = data ? Math.min(data.media_bytes / data.limit_bytes, 1) : 0;
  // Sources that never downloaded anything have nothing to clear.
  const cached = data?.sources.filter((source) => source.bytes > 0) ?? [];
  const clearable = cached.some((source) => !source.active);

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

          <div className="mt-4 flex flex-wrap items-center gap-3">
            <Button variant="danger" disabled={!clearable} onClick={() => setConfirming(true)}>
              <Trash2 aria-hidden className="size-4" /> Clear all downloaded media
            </Button>
            {clear.data && (
              <span role="status" className="text-sm text-muted">
                Freed {bytes(clear.data.freed_bytes) ?? "0 B"}
                {clear.data.skipped_in_use > 0
                  ? `; ${clear.data.skipped_in_use} in use ${clear.data.skipped_in_use === 1 ? "was" : "were"} kept`
                  : ""}
                .
              </span>
            )}
            {clear.isError && (
              <span role="alert" className="text-sm text-danger">
                {clear.error.message}
              </span>
            )}
          </div>

          <LimitForm key={data.limit_bytes} usage={data} />

          <dl className="mt-5 grid grid-cols-2 gap-1 text-xs text-muted sm:grid-cols-3">
            <dt>Conversion segments</dt>
            <dd className="sm:col-span-2">{bytes(data.conversion_bytes)}</dd>
            <dt>Artwork</dt>
            <dd className="sm:col-span-2">{bytes(data.artwork_bytes)}</dd>
            <dt>Backups</dt>
            <dd className="sm:col-span-2">{bytes(data.backup_bytes)}</dd>
          </dl>

          <h3 className="mt-5 font-sans text-sm font-semibold">Downloaded titles</h3>
          {cached.length === 0 ? (
            <p className="mt-1 text-sm text-muted">Nothing is downloaded right now.</p>
          ) : (
            <ul className="mt-1 divide-y divide-line text-sm">
              {cached.map((source) => (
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
                      disabled={clear.isPending}
                      aria-label={`Clear downloaded data for ${source.title ?? source.name ?? "removed source"}`}
                      onClick={() => clear.mutate(source.source_id)}
                    >
                      Clear
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
      <Modal
        open={confirming}
        onOpenChange={setConfirming}
        title="Clear all downloaded media?"
        description="Everything not playing or downloading right now is deleted from disk. Titles, sources, watch progress, and settings stay; watching again downloads the media again."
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
