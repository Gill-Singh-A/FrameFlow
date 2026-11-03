import { LoaderCircle } from "lucide-react";
import { useState } from "react";
import { useAttachSource, useSourceCandidates } from "../../api/hooks";
import type { Source } from "../../api/types";
import { Artwork } from "../../components/Artwork";
import { Button } from "../../components/Button";
import { Modal } from "../../components/Modal";
import { typeLabel } from "../../components/format";
import { useDebounced } from "../../hooks/useDebounced";

export function AttachDialog({
  source,
  open,
  onOpenChange,
}: {
  source: Source;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [text, setText] = useState("");
  const q = useDebounced(text.trim(), 300);
  const candidates = useSourceCandidates(source.id, q, open);
  const attach = useAttachSource(source.id);

  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title="Match to a title"
      description="Pick the title this source contains. This doesn't start any download."
    >
      <input
        type="search"
        value={text}
        onChange={(event) => setText(event.target.value)}
        maxLength={200}
        aria-label="Search for the title"
        placeholder={source.display_name}
        className="w-full rounded-lg bg-raised px-3 py-2 ring-1 ring-line outline-none placeholder:text-faint focus:ring-2 focus:ring-glow"
      />
      <div className="min-h-32 overflow-y-auto">
        {candidates.isPending && (
          <div className="grid place-items-center py-10" aria-label="Loading">
            <LoaderCircle aria-hidden className="size-6 animate-spin text-glow" />
          </div>
        )}
        {candidates.isError && (
          <p role="alert" className="text-sm text-danger">
            {candidates.error.message}
          </p>
        )}
        {candidates.data?.candidates.length === 0 && (
          <p className="py-8 text-center text-sm text-muted">
            No matches found. Try a different search.
          </p>
        )}
        <ul className="space-y-2">
          {candidates.data?.candidates.map((candidate) => (
            <li
              key={`${candidate.provider}:${candidate.external_id}`}
              className="flex items-center gap-3 rounded-lg bg-raised p-2"
            >
              <Artwork
                src={candidate.poster_url}
                title={candidate.title}
                className="aspect-[2/3] w-12 shrink-0 rounded"
              />
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-medium">{candidate.title}</p>
                <p className="text-xs text-faint">
                  {[typeLabel(candidate), candidate.year, candidate.provider_name]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
              </div>
              <Button
                aria-label={`Use: ${candidate.title}`}
                className="!px-3 !py-1.5"
                disabled={attach.isPending}
                onClick={() =>
                  attach.mutate(
                    { provider: candidate.provider, external_id: candidate.external_id },
                    { onSuccess: () => onOpenChange(false) },
                  )
                }
              >
                Use
              </Button>
            </li>
          ))}
        </ul>
      </div>
      {attach.isError && (
        <p role="alert" className="text-sm text-danger">
          {attach.error.message}
        </p>
      )}
    </Modal>
  );
}
