import { LoaderCircle } from "lucide-react";
import { useState } from "react";
import { useCandidates, useConfirmMatch } from "../../api/hooks";
import type { MatchCandidate, MediaDetail } from "../../api/types";
import { Artwork } from "../../components/Artwork";
import { Button } from "../../components/Button";
import { Modal } from "../../components/Modal";
import { typeLabel } from "../../components/format";
import { useDebounced } from "../../hooks/useDebounced";

export function MatchDialog({
  item,
  open,
  onOpenChange,
}: {
  item: MediaDetail;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [text, setText] = useState("");
  const q = useDebounced(text.trim(), 300);
  const candidates = useCandidates(item.id, q, open);
  const confirm = useConfirmMatch(item.id);

  const isCurrent = (candidate: MatchCandidate) =>
    candidate.provider === item.metadata.provider &&
    candidate.external_id === item.metadata.external_id;

  const choose = (candidate: MatchCandidate) =>
    confirm.mutate(
      { provider: candidate.provider, external_id: candidate.external_id, confidence: 1 },
      { onSuccess: () => onOpenChange(false) },
    );

  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title="Fix metadata match"
      description="Pick the correct title. This replaces the details and artwork shown here."
    >
      <input
        type="search"
        value={text}
        onChange={(event) => setText(event.target.value)}
        maxLength={200}
        aria-label="Search for the correct title"
        placeholder={item.title}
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
            {candidates.data.providers.some((p) => p.status === "unavailable")
              ? "Metadata providers are unavailable right now."
              : "No matches found."}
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
                <p className="text-xs text-faint">
                  {Math.round(candidate.confidence * 100)}% likely
                </p>
              </div>
              <Button
                aria-label={`${isCurrent(candidate) ? "Current" : "Use"}: ${candidate.title}`}
                className="!px-3 !py-1.5"
                disabled={confirm.isPending || isCurrent(candidate)}
                onClick={() => choose(candidate)}
              >
                {isCurrent(candidate) ? "Current" : "Use"}
              </Button>
            </li>
          ))}
        </ul>
      </div>
      {confirm.isError && (
        <p role="alert" className="text-sm text-danger">
          {confirm.error.message}
        </p>
      )}
    </Modal>
  );
}
