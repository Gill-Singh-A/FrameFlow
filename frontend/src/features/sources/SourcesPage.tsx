import { LoaderCircle, Plus, Search, Waypoints } from "lucide-react";
import { useState } from "react";
import {
  useCatalogProviders,
  useCatalogSearch,
  useImportCatalog,
  useSources,
} from "../../api/hooks";
import type { CatalogResult } from "../../api/types";
import { Button } from "../../components/Button";
import { EmptyState, ErrorState } from "../../components/States";
import { useDebounced } from "../../hooks/useDebounced";
import { ImportDialog } from "./ImportDialog";
import { SourceCard } from "./SourceCard";

function CatalogRow({ result, mediaId }: { result: CatalogResult; mediaId?: string }) {
  const add = useImportCatalog();
  return (
    <li className="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-raised p-3">
      <div className="min-w-0 flex-1">
        <p className="font-medium">
          {result.title}
          {result.year && <span className="text-faint"> ({result.year})</span>}
        </p>
        <p className="text-xs text-muted">
          {result.provider_name} declares: {result.rights_statement}
        </p>
        {add.isError && (
          <p role="alert" className="text-sm text-danger">
            {add.error.message}
          </p>
        )}
      </div>
      <Button
        aria-label={`Add source: ${result.title}`}
        disabled={add.isPending || add.isSuccess}
        onClick={() =>
          add.mutate({
            provider_id: result.provider_id,
            source_id: result.source_id,
            ...(mediaId ? { media_id: mediaId } : {}),
          })
        }
      >
        {add.isPending ? (
          <LoaderCircle aria-hidden className="size-4 animate-spin" />
        ) : (
          <Plus aria-hidden className="size-4" />
        )}
        {add.isSuccess ? "Added" : "Add source"}
      </Button>
    </li>
  );
}

/** Searches enabled open catalogs. On a title page, what is added attaches to it. */
export function CatalogSection({
  mediaId,
  initialQuery = "",
}: {
  mediaId?: string;
  initialQuery?: string;
} = {}) {
  const providers = useCatalogProviders();
  const [text, setText] = useState(initialQuery);
  const q = useDebounced(text.trim(), 400);
  const enabled = providers.data?.filter((provider) => provider.enabled) ?? [];
  const search = useCatalogSearch(q, enabled.length > 0);

  if (providers.isPending || providers.isError) return null;

  if (enabled.length === 0) {
    return (
      <section className="rounded-xl bg-surface p-5 text-sm text-muted ring-1 ring-line">
        <h2 className="mb-1 text-lg font-semibold text-paper">Open catalogs</h2>
        No catalog is turned on. To find public-domain and openly licensed films, set{" "}
        <code className="text-paper">CATALOG_INTERNET_ARCHIVE_ENABLED=true</code> in the server's{" "}
        <code className="text-paper">.env</code> file and restart.
      </section>
    );
  }

  return (
    <section className="space-y-3 rounded-xl bg-surface p-5 ring-1 ring-line">
      <div>
        <h2 className="text-lg font-semibold">Open catalogs</h2>
        {enabled.map((provider) => (
          <p key={provider.id} className="text-sm text-muted">
            {provider.display_name}: {provider.source_policy}
          </p>
        ))}
      </div>
      <div className="relative">
        <Search
          aria-hidden
          className="absolute top-1/2 left-3 size-4 -translate-y-1/2 text-faint"
        />
        <input
          type="search"
          value={text}
          onChange={(event) => setText(event.target.value)}
          maxLength={200}
          aria-label="Search open catalogs"
          placeholder="Search open catalogs"
          className="w-full rounded-lg bg-raised py-2 pr-3 pl-9 ring-1 ring-line outline-none placeholder:text-faint focus:ring-2 focus:ring-glow"
        />
      </div>
      {search.isFetching && <div className="skeleton h-14 rounded-lg" aria-label="Loading" />}
      {search.isError && <ErrorState error={search.error} onRetry={() => void search.refetch()} />}
      {search.data?.unavailable.map((name) => (
        <p key={name} role="alert" className="text-sm text-danger">
          {name} is unavailable right now.
        </p>
      ))}
      {search.data && !search.isFetching && search.data.results.length === 0 && q && (
        <p className="text-sm text-muted">No openly licensed matches.</p>
      )}
      {search.data && search.data.results.length > 0 && (
        <ul className="space-y-2">
          {search.data.results.map((result) => (
            <CatalogRow
              key={`${result.provider_id}:${result.source_id}`}
              result={result}
              mediaId={mediaId}
            />
          ))}
        </ul>
      )}
    </section>
  );
}

export function SourcesPage() {
  const [importing, setImporting] = useState(false);
  const { data, error, isPending, refetch } = useSources();
  return (
    <div className="mx-auto max-w-4xl space-y-6 px-4 pt-24 pb-12 md:px-10">
      <div className="flex items-center justify-between gap-4">
        <h1 className="text-3xl font-bold tracking-tight">Sources</h1>
        <Button variant="primary" onClick={() => setImporting(true)}>
          <Plus aria-hidden className="size-4" /> Add source
        </Button>
      </div>
      <CatalogSection />
      {isPending && <div className="skeleton h-32 rounded-xl" aria-label="Loading" />}
      {error && <ErrorState error={error} onRetry={() => void refetch()} />}
      {data?.items.length === 0 && (
        <EmptyState icon={Waypoints} title="No sources yet">
          <p>Add a torrent or magnet link for media you're authorized to access.</p>
        </EmptyState>
      )}
      {data && data.items.length > 0 && (
        <ul className="space-y-3">
          {data.items.map((source) => (
            <SourceCard key={source.id} source={source} showTitle />
          ))}
        </ul>
      )}
      <ImportDialog open={importing} onOpenChange={setImporting} />
    </div>
  );
}
