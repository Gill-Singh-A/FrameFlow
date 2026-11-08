import { ChevronDown, ChevronRight, Globe, LoaderCircle, Plus, Search } from "lucide-react";
import { useState } from "react";
import { useCatalogProviders, useSources } from "../../api/hooks";
import type { Source } from "../../api/types";
import { Button } from "../../components/Button";
import { ErrorState } from "../../components/States";
import { ImportDialog } from "./ImportDialog";
import { SourceCard } from "./SourceCard";
import { CatalogSection } from "./SourcesPage";
import { TorrentSearchDialog } from "./TorrentSearchDialog";

function sourceSummary(sources: Source[]): { text: string; busy: boolean } {
  if (sources.length === 0) return { text: "No sources", busy: false };

  const inspecting = sources.filter((s) => s.availability_status === "inspecting").length;
  if (inspecting > 0) {
    return { text: `Fetching source details (${inspecting} inspecting)`, busy: true };
  }

  const ready = sources.filter((s) => s.availability_status === "ready").length;
  const downloading = sources.filter((s) => s.health.downloading).length;
  const total = sources.length;

  const parts: string[] = [];
  if (ready === total) {
    parts.push(`${ready} source${ready === 1 ? "" : "s"} ready`);
  } else {
    parts.push(`${ready}/${total} sources ready`);
  }
  if (downloading > 0) {
    parts.push(`${downloading} downloading`);
  }
  return { text: parts.join(" · "), busy: downloading > 0 };
}

export function SourcesPanel({ mediaId, title }: { mediaId: string; title: string }) {
  const [open, setOpen] = useState(false);
  const [importing, setImporting] = useState(false);
  const [searching, setSearching] = useState(false);
  const [torrentSearching, setTorrentSearching] = useState(false);
  const { data, error, isPending, refetch } = useSources(mediaId);
  const catalogs = useCatalogProviders();
  const catalogOn = catalogs.data?.some((provider) => provider.enabled) ?? false;
  const sources = data?.items ?? [];
  const empty = sources.length === 0;
  const summary = sourceSummary(sources);

  return (
    <section aria-labelledby="sources-heading" className="space-y-3">
      <button
        type="button"
        className="flex w-full items-center gap-3 text-left"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-controls="sources-body"
      >
        {open ? (
          <ChevronDown aria-hidden className="size-5 shrink-0 text-faint" />
        ) : (
          <ChevronRight aria-hidden className="size-5 shrink-0 text-faint" />
        )}
        <h2 id="sources-heading" className="text-2xl font-semibold">
          Sources
        </h2>
        {!isPending && !open && (
          <span className="flex items-center gap-1.5 text-sm text-muted">
            {summary.busy && <LoaderCircle aria-hidden className="size-3.5 animate-spin" />}
            {summary.text}
          </span>
        )}
      </button>

      {open && (
        <div id="sources-body" className="space-y-3">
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
          {isPending && <div className="skeleton h-24 rounded-xl" aria-label="Loading" />}
          {error && <ErrorState error={error} onRetry={() => void refetch()} />}
          {empty && !isPending && (
            <div className="space-y-2 rounded-xl bg-surface p-5 text-sm text-muted ring-1 ring-line">
              <p className="font-medium text-paper">Nothing to play yet.</p>
              <p>
                Adding a title to your library saves its description, not the video. To watch it,
                attach a source:{" "}
                {catalogOn ? "find it in an open catalog below, or " : ""}use{" "}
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
          {sources.length > 0 && (
            <ul className="space-y-3">
              {sources.map((source) => (
                <SourceCard key={source.id} source={source} />
              ))}
            </ul>
          )}
        </div>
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
