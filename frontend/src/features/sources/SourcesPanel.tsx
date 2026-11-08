import { Globe, Plus, Search } from "lucide-react";
import { useState } from "react";
import { useCatalogProviders, useSources } from "../../api/hooks";
import { Button } from "../../components/Button";
import { ErrorState } from "../../components/States";
import { ImportDialog } from "./ImportDialog";
import { SourceCard } from "./SourceCard";
import { CatalogSection } from "./SourcesPage";
import { TorrentSearchDialog } from "./TorrentSearchDialog";

export function SourcesPanel({ mediaId, title }: { mediaId: string; title: string }) {
  const [importing, setImporting] = useState(false);
  const [searching, setSearching] = useState(false);
  const [torrentSearching, setTorrentSearching] = useState(false);
  const { data, error, isPending, refetch } = useSources(mediaId);
  const catalogs = useCatalogProviders();
  const catalogOn = catalogs.data?.some((provider) => provider.enabled) ?? false;
  const empty = data?.items.length === 0;

  return (
    <section aria-labelledby="sources-heading" className="space-y-3">
      <div className="flex items-center justify-between gap-4">
        <h2 id="sources-heading" className="text-2xl font-semibold">
          Sources
        </h2>
        <div className="flex flex-wrap gap-2">
          <Button variant="ghost" onClick={() => setTorrentSearching(true)}>
            <Globe aria-hidden className="size-4" /> Find torrents
          </Button>
          {catalogOn && !empty && (
            <Button variant="ghost" onClick={() => setSearching((on) => !on)}>
              <Search aria-hidden className="size-4" /> Find in open catalogs
            </Button>
          )}
          <Button onClick={() => setImporting(true)}>
            <Plus aria-hidden className="size-4" /> Add source
          </Button>
        </div>
      </div>
      {isPending && <div className="skeleton h-24 rounded-xl" aria-label="Loading" />}
      {error && <ErrorState error={error} onRetry={() => void refetch()} />}
      {empty && (
        <div className="space-y-2 rounded-xl bg-surface p-5 text-sm text-muted ring-1 ring-line">
          <p className="font-medium text-paper">Nothing to play yet.</p>
          <p>
            Adding a title to your library saves its description, not the video. To watch it, attach
            a source: {catalogOn ? "find it in an open catalog below, or " : ""}use{" "}
            <strong className="text-paper">Add source</strong> for a torrent file or magnet link
            you're authorized to use.
          </p>
          {!catalogOn && (
            <p>
              Public-domain and openly licensed films can come from the Internet Archive: set{" "}
              <code className="text-paper">CATALOG_INTERNET_ARCHIVE_ENABLED=true</code> on the
              server and restart.
            </p>
          )}
        </div>
      )}
      {catalogOn && (empty || searching) && (
        <CatalogSection mediaId={mediaId} initialQuery={title} />
      )}
      {data && data.items.length > 0 && (
        <ul className="space-y-3">
          {data.items.map((source) => (
            <SourceCard key={source.id} source={source} />
          ))}
        </ul>
      )}
      <ImportDialog open={importing} onOpenChange={setImporting} mediaId={mediaId} />
      <TorrentSearchDialog
        open={torrentSearching}
        onOpenChange={setTorrentSearching}
        mediaId={mediaId}
        initialQuery={title}
      />
    </section>
  );
}
