import { Plus } from "lucide-react";
import { useState } from "react";
import { useSources } from "../../api/hooks";
import { Button } from "../../components/Button";
import { ErrorState } from "../../components/States";
import { ImportDialog } from "./ImportDialog";
import { SourceCard } from "./SourceCard";

export function SourcesPanel({ mediaId }: { mediaId: string }) {
  const [importing, setImporting] = useState(false);
  const { data, error, isPending, refetch } = useSources(mediaId);

  return (
    <section aria-labelledby="sources-heading" className="space-y-3">
      <div className="flex items-center justify-between gap-4">
        <h2 id="sources-heading" className="text-2xl font-semibold">
          Sources
        </h2>
        <Button onClick={() => setImporting(true)}>
          <Plus aria-hidden className="size-4" /> Add source
        </Button>
      </div>
      {isPending && <div className="skeleton h-24 rounded-xl" aria-label="Loading" />}
      {error && <ErrorState error={error} onRetry={() => void refetch()} />}
      {data?.items.length === 0 && (
        <p className="rounded-xl bg-surface p-5 text-sm text-muted ring-1 ring-line">
          No source is attached to this title yet. Add a torrent or magnet link that you're
          authorized to use.
        </p>
      )}
      {data && data.items.length > 0 && (
        <ul className="space-y-3">
          {data.items.map((source) => (
            <SourceCard key={source.id} source={source} />
          ))}
        </ul>
      )}
      <p className="text-xs text-faint">
        Playback isn't available yet, so sources can be inspected but not played.
      </p>
      <ImportDialog open={importing} onOpenChange={setImporting} mediaId={mediaId} />
    </section>
  );
}
