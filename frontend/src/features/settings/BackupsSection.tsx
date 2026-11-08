import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useState } from "react";
import { ApiError, api } from "../../api/client";
import type { Backup } from "../../api/types";
import { Button } from "../../components/Button";
import { Modal } from "../../components/Modal";
import { bytes } from "../sources/SourceCard";

export function BackupsSection() {
  const client = useQueryClient();
  const backups = useQuery({
    queryKey: ["backups"],
    queryFn: ({ signal }) => api<Backup[]>("/backups", { signal }),
  });
  const [artwork, setArtwork] = useState(false);
  const [deleting, setDeleting] = useState<Backup | null>(null);
  const create = useMutation({
    mutationFn: () =>
      api<Backup>("/backups", {
        method: "POST",
        body: JSON.stringify({ include_artwork: artwork }),
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: ["backups"] }),
  });
  const remove = useMutation({
    mutationFn: (name: string) => api<undefined>(`/backups/${name}`, { method: "DELETE" }),
    onSuccess: () => {
      setDeleting(null);
      return client.invalidateQueries({ queryKey: ["backups"] });
    },
  });

  return (
    <section className="rounded-xl bg-surface p-5 ring-1 ring-line" aria-labelledby="backups-title">
      <h2 id="backups-title" className="mb-1 text-lg font-semibold">
        Backups
      </h2>
      <p className="mb-4 text-sm text-muted">
        A backup holds your library, sources, watch progress, settings, paired devices, and torrent
        state, including tracker credentials. Downloaded media isn't included. Keep backup files
        private.
      </p>
      <div className="flex flex-wrap items-center gap-4">
        <Button onClick={() => create.mutate()} disabled={create.isPending}>
          {create.isPending ? "Backing up…" : "Back up now"}
        </Button>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            className="size-4 accent-glow"
            checked={artwork}
            onChange={(event) => setArtwork(event.target.checked)}
          />
          Include artwork
        </label>
      </div>
      {create.isError && (
        <p role="alert" className="mt-2 text-sm text-danger">
          {create.error instanceof ApiError ? create.error.message : "The backup failed."}
        </p>
      )}
      <ul className="mt-4 divide-y divide-line text-sm">
        {backups.data?.length === 0 && <li className="py-2 text-muted">No backups yet.</li>}
        {backups.data?.map((backup) => (
          <li key={backup.name} className="flex items-center gap-3 py-2">
            <span className="min-w-0 flex-1">
              <span className="block">{new Date(backup.created_at).toLocaleString()}</span>
              <span className="block truncate text-xs text-faint">
                {bytes(backup.size_bytes)} · {backup.includes.join(", ")} · FrameFlow{" "}
                {backup.app_version ?? "?"}
              </span>
            </span>
            <a
              href={`/api/v1/backups/${backup.name}`}
              download
              aria-label={`Download backup from ${new Date(backup.created_at).toLocaleString()}`}
              className="rounded-full p-2 hover:bg-paper/10"
            >
              <Download aria-hidden className="size-4" />
            </a>
            <Button variant="ghost" onClick={() => setDeleting(backup)}>
              Delete
            </Button>
          </li>
        ))}
      </ul>
      <details className="mt-4 text-sm">
        <summary className="cursor-pointer text-muted">Restoring a backup</summary>
        <p className="mt-2 text-muted">
          Restoring replaces the database and torrent state, so FrameFlow must be stopped first. The
          current files are moved aside, not deleted.
        </p>
        <pre className="mt-2 overflow-x-auto rounded bg-raised p-3 text-xs">
          {`# From a source checkout
scripts/frameflow restore frameflow-backup-….tar.gz

# With Docker
docker compose stop frameflow
docker compose run --rm frameflow frameflow restore /data/backups/frameflow-backup-….tar.gz
docker compose start frameflow`}
        </pre>
      </details>
      <Modal
        open={deleting !== null}
        onOpenChange={(open) => !open && setDeleting(null)}
        title="Delete this backup?"
        description="The backup file is removed from the server. This can't be undone."
      >
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={() => setDeleting(null)}>
            Keep
          </Button>
          <Button variant="danger" onClick={() => deleting && remove.mutate(deleting.name)}>
            Delete backup
          </Button>
        </div>
      </Modal>
    </section>
  );
}
