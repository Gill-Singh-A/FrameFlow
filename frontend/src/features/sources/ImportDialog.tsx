import { FileUp, Link2, LoaderCircle } from "lucide-react";
import { useState } from "react";
import { useImportMagnet, useImportTorrent } from "../../api/hooks";
import { Button } from "../../components/Button";
import { Modal } from "../../components/Modal";

type Mode = "file" | "magnet";

export function ImportDialog({
  open,
  onOpenChange,
  mediaId,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  mediaId?: string;
}) {
  const [mode, setMode] = useState<Mode>("file");
  const [file, setFile] = useState<File | null>(null);
  const [magnet, setMagnet] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const importTorrent = useImportTorrent();
  const importMagnet = useImportMagnet();
  const active = mode === "file" ? importTorrent : importMagnet;
  const ready = confirmed && (mode === "file" ? file !== null : magnet.trim().length > 0);

  const close = (next: boolean) => {
    onOpenChange(next);
    if (!next) {
      setFile(null);
      setMagnet("");
      setConfirmed(false);
      importTorrent.reset();
      importMagnet.reset();
    }
  };

  const submit = () => {
    const onSuccess = () => close(false);
    if (mode === "file" && file) importTorrent.mutate({ file, mediaId }, { onSuccess });
    if (mode === "magnet") importMagnet.mutate({ uri: magnet.trim(), mediaId }, { onSuccess });
  };

  return (
    <Modal
      open={open}
      onOpenChange={close}
      title="Add your own source"
      description="Adding a source reads its details only. Nothing downloads."
    >
      <div role="group" aria-label="Source type" className="flex gap-2">
        {(
          [
            ["file", "Torrent file", FileUp],
            ["magnet", "Magnet link", Link2],
          ] as const
        ).map(([value, label, Icon]) => (
          <button
            key={value}
            type="button"
            aria-pressed={mode === value}
            onClick={() => setMode(value)}
            className={`flex items-center gap-2 rounded-full px-4 py-1.5 text-sm transition ${
              mode === value ? "bg-glow font-semibold text-ink" : "bg-raised text-muted"
            }`}
          >
            <Icon aria-hidden className="size-4" /> {label}
          </button>
        ))}
      </div>

      {mode === "file" ? (
        <label className="text-sm text-muted">
          Choose a .torrent file
          <input
            type="file"
            accept=".torrent,application/x-bittorrent"
            onChange={(event) => setFile(event.target.files?.[0] ?? null)}
            className="mt-1 block w-full rounded-lg bg-raised p-2 text-sm text-paper ring-1 ring-line file:mr-3 file:rounded file:border-0 file:bg-paper/15 file:px-3 file:py-1 file:text-paper"
          />
        </label>
      ) : (
        <label className="text-sm text-muted">
          Magnet link
          <textarea
            value={magnet}
            onChange={(event) => setMagnet(event.target.value)}
            rows={3}
            maxLength={8192}
            spellCheck={false}
            className="mt-1 block w-full resize-none rounded-lg bg-raised p-2 font-mono text-xs text-paper ring-1 ring-line outline-none focus:ring-2 focus:ring-glow"
          />
        </label>
      )}

      <label className="flex items-start gap-3 rounded-lg bg-raised p-3 text-sm">
        <input
          type="checkbox"
          checked={confirmed}
          onChange={(event) => setConfirmed(event.target.checked)}
          className="mt-0.5 size-4 shrink-0 accent-glow"
        />
        <span>
          I own this media or am otherwise authorized to access it. FrameFlow records this
          confirmation locally. It can't verify rights for you.
        </span>
      </label>

      {active.isError && (
        <p role="alert" className="text-sm text-danger">
          {active.error.message}
        </p>
      )}

      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={() => close(false)}>
          Cancel
        </Button>
        <Button variant="primary" disabled={!ready || active.isPending} onClick={submit}>
          {active.isPending && <LoaderCircle aria-hidden className="size-4 animate-spin" />}
          Add source
        </Button>
      </div>
    </Modal>
  );
}
