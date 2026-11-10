import {
  CircleAlert,
  Download,
  FileText,
  Film,
  LoaderCircle,
  Search,
  Square,
  Trash2,
} from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import {
  useInspectSource,
  useRemoveSource,
  useSelectFiles,
  useStartDownload,
  useStopDownload,
} from "../../api/hooks";
import type { Availability, Source, SourceFile } from "../../api/types";
import { Button } from "../../components/Button";
import { Modal } from "../../components/Modal";
import { healthLine } from "../player/SourceSwitcher";
import { AttachDialog } from "./AttachDialog";

export function bytes(size: number | null): string | null {
  if (size === null) return null;
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = size;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value >= 10 || unit === 0 ? value.toFixed(0) : value.toFixed(1)} ${units[unit]}`;
}

/** States what is known about rights. It never calls a source verified or legal. */
export function rightsLabel(source: Source): string {
  switch (source.authorization_state) {
    case "authorized_catalog":
      return `${source.provider_name} declares: ${source.rights_statement ?? "open license"}`;
    case "user_supplied": {
      const date = source.rights_confirmation_at
        ? new Date(source.rights_confirmation_at).toLocaleDateString("en", { dateStyle: "medium" })
        : null;
      return date ? `Added by you. You confirmed access on ${date}.` : "Added by you.";
    }
    case "disabled":
      return "This catalog is turned off, so FrameFlow won't use this source.";
    default:
      return "Rights are unknown, so FrameFlow won't use this source.";
  }
}

const statusLabels: Record<Availability, string> = {
  pending_metadata: "Needs inspection",
  inspecting: "Asking peers for details",
  ready: "Details available",
  metadata_timeout: "No peers responded",
  rejected: "Rejected as unsafe or invalid",
  failed: "Inspection failed",
};

function defaultSelection(files: SourceFile[]): Set<number> {
  const selected = files.filter((file) => file.is_selected);
  if (selected.length > 0) return new Set(selected.map((file) => file.index));
  const videos = files.filter((file) => file.media_kind === "video");
  // A single-title pack suggests its largest video. Episode packs are left to the user.
  if (videos.some((file) => file.episode !== null)) return new Set();
  const largest = videos.toSorted((a, b) => b.size_bytes - a.size_bytes)[0];
  return new Set(largest ? [largest.index] : []);
}

function FilePicker({ source }: { source: Source }) {
  const [chosen, setChosen] = useState(() => defaultSelection(source.files));
  const save = useSelectFiles(source.id);
  const saved = new Set(source.files.filter((f) => f.is_selected).map((f) => f.index));
  const unchanged = chosen.size === saved.size && [...chosen].every((index) => saved.has(index));

  const toggle = (index: number) =>
    setChosen((current) => {
      const next = new Set(current);
      if (!next.delete(index)) next.add(index);
      return next;
    });

  if (source.files.length === 0) {
    return <p className="text-sm text-muted">This torrent has no playable or subtitle files.</p>;
  }

  return (
    <div className="space-y-2">
      <ul className="divide-y divide-line rounded-lg bg-raised">
        {source.files.map((file) => {
          const Icon = file.media_kind === "video" ? Film : FileText;
          const episode =
            file.episode !== null
              ? `S${String(file.season ?? 1).padStart(2, "0")}E${String(file.episode).padStart(2, "0")}`
              : null;
          return (
            <li key={file.index}>
              <label className="flex items-center gap-3 px-3 py-2 text-sm">
                <input
                  type="checkbox"
                  checked={chosen.has(file.index)}
                  onChange={() => toggle(file.index)}
                  className="size-4 shrink-0 accent-glow"
                />
                <Icon aria-hidden className="size-4 shrink-0 text-faint" />
                <span className="min-w-0 flex-1 break-all">{file.path}</span>
                {episode && <span className="shrink-0 text-xs text-glow">{episode}</span>}
                <span className="shrink-0 text-xs text-faint">{bytes(file.size_bytes)}</span>
              </label>
            </li>
          );
        })}
      </ul>
      <div className="flex items-center gap-3">
        <Button
          disabled={unchanged || save.isPending}
          onClick={() => save.mutate([...chosen].sort((a, b) => a - b))}
        >
          Save selection
        </Button>
        <span className="text-xs text-faint">
          {unchanged && saved.size > 0 ? "Selection saved." : "Saving downloads nothing."}
        </span>
      </div>
      {save.isError && (
        <p role="alert" className="text-sm text-danger">
          {save.error.message}
        </p>
      )}
    </div>
  );
}

function RemoveDialog({
  source,
  open,
  onOpenChange,
}: {
  source: Source;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [deleteData, setDeleteData] = useState(false);
  const remove = useRemoveSource();
  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title="Remove this source?"
      description="The title stays in your library. Any cached data stays unless you choose otherwise."
    >
      <label className="flex items-start gap-3 rounded-lg bg-raised p-3 text-sm">
        <input
          type="checkbox"
          checked={deleteData}
          onChange={(event) => setDeleteData(event.target.checked)}
          className="mt-0.5 size-4 shrink-0 accent-glow"
        />
        <span>Also delete this source's cached data</span>
      </label>
      {remove.isError && (
        <p role="alert" className="text-sm text-danger">
          {remove.error.message}
        </p>
      )}
      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={() => onOpenChange(false)}>
          Keep
        </Button>
        <Button
          variant="danger"
          disabled={remove.isPending}
          onClick={() =>
            remove.mutate({ id: source.id, deleteData }, { onSuccess: () => onOpenChange(false) })
          }
        >
          Remove source
        </Button>
      </div>
    </Modal>
  );
}

function DownloadProgress({ source }: { source: Source }) {
  const { health } = source;
  if (!health.downloading) return null;
  const pct = health.download_progress ?? 0;
  const rate = health.download_rate;
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between text-xs text-muted">
        <span>Downloading… {(pct * 100).toFixed(1)}%</span>
        {rate !== null && rate > 0 && <span>{bytes(rate)}/s</span>}
      </div>
      <div
        className="h-1.5 rounded-full bg-line"
        role="progressbar"
        aria-valuenow={Math.round(pct * 100)}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div
          className="h-full rounded-full bg-glow transition-all"
          style={{ width: `${pct * 100}%` }}
        />
      </div>
    </div>
  );
}

export function SourceCard({ source, showTitle = false }: { source: Source; showTitle?: boolean }) {
  const [removing, setRemoving] = useState(false);
  const [attaching, setAttaching] = useState(false);
  const inspect = useInspectSource();
  const startDownload = useStartDownload();
  const stopDownload = useStopDownload();
  const status = source.availability_status;
  const canInspect =
    source.kind === "magnet" && !["ready", "inspecting", "rejected"].includes(status);
  const usable = ["authorized_catalog", "user_supplied"].includes(source.authorization_state);
  const facts = [
    bytes(source.total_size_bytes),
    source.file_count !== null && `${source.file_count} file${source.file_count === 1 ? "" : "s"}`,
    source.hidden_file_count > 0 && `${source.hidden_file_count} non-media hidden`,
  ].filter(Boolean);

  return (
    <li className="space-y-3 rounded-xl bg-surface p-4 ring-1 ring-line">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="font-sans font-semibold break-words">{source.display_name}</h3>
          <p className="text-sm text-muted">
            {rightsLabel(source)}
            {source.rights_url && (
              <>
                {" "}
                <a
                  href={source.rights_url}
                  target="_blank"
                  rel="noreferrer"
                  className="underline hover:text-paper"
                >
                  License
                </a>
              </>
            )}
          </p>
          {facts.length > 0 && <p className="text-xs text-faint">{facts.join(" · ")}</p>}
          {source.health.last_status && <p className="text-xs text-faint">{healthLine(source)}</p>}
        </div>
        <span
          className={`flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs ${
            status === "ready" ? "bg-ok/10 text-ok" : "bg-glow/10 text-glow-soft"
          }`}
        >
          {status === "inspecting" && <LoaderCircle aria-hidden className="size-3 animate-spin" />}
          {statusLabels[status]}
        </span>
      </div>

      {source.status_message && (
        <p className="flex items-start gap-2 text-sm text-muted">
          <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-glow" />
          {source.status_message}
        </p>
      )}

      {showTitle &&
        (source.media_id ? (
          <p className="text-sm text-muted">
            Linked to{" "}
            <Link to={`/title/${source.media_id}`} className="text-paper underline">
              {source.media_title}
            </Link>
          </p>
        ) : (
          <p className="text-sm text-muted">Not matched to a title yet.</p>
        ))}

      {status === "ready" && usable && <FilePicker source={source} />}

      <DownloadProgress source={source} />

      {inspect.isError && (
        <p role="alert" className="text-sm text-danger">
          {inspect.error.message}
        </p>
      )}
      {startDownload.isError && (
        <p role="alert" className="text-sm text-danger">
          {startDownload.error.message}
        </p>
      )}

      <div className="flex flex-wrap gap-2">
        {canInspect && (
          <Button
            variant="primary"
            disabled={inspect.isPending || !usable}
            onClick={() => inspect.mutate(source.id)}
          >
            <Search aria-hidden className="size-4" />
            {status === "pending_metadata" ? "Inspect" : "Try again"}
          </Button>
        )}
        {status === "ready" && usable && !source.health.downloading && (
          <Button
            disabled={startDownload.isPending}
            onClick={() => startDownload.mutate(source.id)}
          >
            <Download aria-hidden className="size-4" /> Download
          </Button>
        )}
        {source.health.downloading && (
          <Button
            variant="ghost"
            disabled={stopDownload.isPending}
            onClick={() => stopDownload.mutate(source.id)}
          >
            <Square aria-hidden className="size-4" /> Stop download
          </Button>
        )}
        {showTitle && !source.media_id && (
          <Button onClick={() => setAttaching(true)}>Match to a title</Button>
        )}
        <Button
          variant="ghost"
          disabled={status === "inspecting"}
          onClick={() => setRemoving(true)}
          aria-label={`Remove source ${source.display_name}`}
        >
          <Trash2 aria-hidden className="size-4" /> Remove
        </Button>
      </div>
      {canInspect && (
        <p className="text-xs text-faint">
          Inspect connects to peers to read the file list. It downloads no media.
        </p>
      )}

      <RemoveDialog source={source} open={removing} onOpenChange={setRemoving} />
      {attaching && <AttachDialog source={source} open={attaching} onOpenChange={setAttaching} />}
    </li>
  );
}
