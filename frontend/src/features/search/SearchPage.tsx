import { CircleAlert, Library, LoaderCircle, Plus, Search, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { useAddToLibrary, useSearch } from "../../api/hooks";
import type { ProviderStatus, SearchResult, TypeFilter } from "../../api/types";
import { Artwork } from "../../components/Artwork";
import { Button } from "../../components/Button";
import { MediaCard } from "../../components/MediaCard";
import { EmptyState, ErrorState, GridSkeleton, gridClass } from "../../components/States";
import { languageName, typeLabel } from "../../components/format";
import { useDebounced } from "../../hooks/useDebounced";

const TYPES: { value: TypeFilter | null; label: string }[] = [
  { value: null, label: "All" },
  { value: "movie", label: "Movies" },
  { value: "series", label: "Series" },
  { value: "documentary", label: "Documentaries" },
];

const LANGUAGES = ["en", "es", "fr", "de", "hi", "it", "ja", "ko", "pt", "zh"];
const GENRES = [
  "Action",
  "Adventure",
  "Animation",
  "Comedy",
  "Crime",
  "Documentary",
  "Drama",
  "Family",
  "Fantasy",
  "History",
  "Horror",
  "Mystery",
  "Romance",
  "Science Fiction",
  "Thriller",
];

function ProviderNotices({ providers }: { providers: ProviderStatus[] }) {
  const issues = providers.filter((p) => p.status === "unavailable" || p.status === "cached");
  const missing = providers.filter((p) => p.status === "not_configured");
  if (issues.length === 0 && missing.length === 0) return null;
  return (
    <ul className="mb-6 space-y-1.5 text-sm text-muted">
      {issues.map((provider) => (
        <li key={provider.provider} className="flex items-start gap-2">
          <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-glow" />
          <span>
            {provider.display_name}: {provider.message}
          </span>
        </li>
      ))}
      {missing.map((provider) => (
        <li key={provider.provider} className="flex items-start gap-2">
          <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-faint" />
          <span>
            {provider.display_name} is not set up, so its results are missing. Settings explains how
            to add it.
          </span>
        </li>
      ))}
    </ul>
  );
}

function ResultRow({ result }: { result: SearchResult }) {
  const add = useAddToLibrary();
  const navigate = useNavigate();
  const meta = [
    typeLabel(result),
    result.year,
    result.language && languageName(result.language),
    result.genres.slice(0, 2).join(", "),
  ].filter(Boolean);

  const open = async () => {
    if (result.media_id) {
      await navigate(`/title/${result.media_id}`);
      return;
    }
    const added = await add.mutateAsync({
      provider: result.provider,
      external_id: result.external_id,
    });
    await navigate(`/title/${added.id}`);
  };

  return (
    <li className="flex gap-4 rounded-xl bg-surface p-3 ring-1 ring-paper/5">
      <Artwork
        src={result.poster_url}
        title={result.title}
        className="aspect-[2/3] w-20 shrink-0 rounded-md sm:w-24"
      />
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <h3 className="font-sans font-semibold">{result.title}</h3>
        <p className="text-xs text-faint">{meta.join(" · ")}</p>
        {result.overview && <p className="line-clamp-2 text-sm text-muted">{result.overview}</p>}
        <div className="mt-auto flex flex-wrap items-center gap-3 pt-2">
          <Button
            aria-label={`${result.media_id ? "Open" : "Add to library"}: ${result.title}`}
            disabled={add.isPending}
            onClick={() => void open().catch(() => undefined)}
          >
            {add.isPending ? (
              <LoaderCircle aria-hidden className="size-4 animate-spin" />
            ) : result.media_id ? (
              <Library aria-hidden className="size-4" />
            ) : (
              <Plus aria-hidden className="size-4" />
            )}
            {result.media_id ? "Open" : "Add to library"}
          </Button>
          <span className="text-xs text-faint">Details from {result.provider_name}</span>
        </div>
        {add.isError && (
          <p role="alert" className="text-sm text-danger">
            {add.error.message}
          </p>
        )}
      </div>
    </li>
  );
}

export function SearchPage() {
  const [params, setParams] = useSearchParams();
  const [text, setText] = useState(params.get("q") ?? "");
  const input = useRef<HTMLInputElement>(null);
  const debounced = useDebounced(text.trim(), 300);

  const type = (params.get("type") as TypeFilter | null) ?? null;
  const genre = params.get("genre");
  const language = params.get("language");
  const yearText = params.get("year");
  const year = yearText && /^\d{4}$/.test(yearText) ? Number(yearText) : null;

  const setFilter = (key: string, value: string | null) => {
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        if (value) next.set(key, value);
        else next.delete(key);
        return next;
      },
      { replace: true },
    );
  };

  useEffect(() => {
    input.current?.focus();
  }, []);

  useEffect(() => {
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        if (debounced) next.set("q", debounced);
        else next.delete("q");
        return next;
      },
      { replace: true },
    );
  }, [debounced, setParams]);

  const search = useSearch(debounced, { type, genre, year, language });
  const data = search.data;
  const noResults = data && data.library.length === 0 && data.discovered.length === 0;
  const selectClass =
    "rounded-lg bg-surface px-3 py-2 text-sm text-paper ring-1 ring-line outline-none focus-visible:ring-glow";

  return (
    <div className="px-4 pt-24 pb-12 md:px-10">
      <div className="relative mx-auto max-w-3xl">
        <Search
          aria-hidden
          className="absolute top-1/2 left-4 size-5 -translate-y-1/2 text-faint"
        />
        <input
          ref={input}
          type="search"
          value={text}
          onChange={(event) => setText(event.target.value)}
          maxLength={200}
          aria-label="Search titles, people, or IDs"
          placeholder="Search titles, people, or IDs like tvmaze:82"
          className="w-full rounded-xl bg-surface py-3.5 pr-12 pl-12 text-lg ring-1 ring-line transition outline-none placeholder:text-faint focus:ring-2 focus:ring-glow [&::-webkit-search-cancel-button]:hidden"
        />
        {text && (
          <button
            type="button"
            aria-label="Clear search"
            onClick={() => {
              setText("");
              input.current?.focus();
            }}
            className="absolute top-1/2 right-3 -translate-y-1/2 rounded-full p-1.5 text-faint hover:text-paper"
          >
            <X aria-hidden className="size-4" />
          </button>
        )}
      </div>

      <div className="mx-auto mt-4 flex max-w-3xl flex-wrap items-center gap-2">
        {TYPES.map(({ value, label }) => (
          <button
            key={label}
            type="button"
            aria-pressed={type === value}
            onClick={() => setFilter("type", value)}
            className={`rounded-full px-4 py-1.5 text-sm transition ${
              type === value
                ? "bg-glow font-semibold text-ink"
                : "bg-surface text-muted hover:text-paper"
            }`}
          >
            {label}
          </button>
        ))}
        <select
          aria-label="Genre"
          value={genre ?? ""}
          onChange={(event) => setFilter("genre", event.target.value || null)}
          className={selectClass}
        >
          <option value="">Any genre</option>
          {GENRES.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
        <select
          aria-label="Language"
          value={language ?? ""}
          onChange={(event) => setFilter("language", event.target.value || null)}
          className={selectClass}
        >
          <option value="">Any language</option>
          {LANGUAGES.map((code) => (
            <option key={code} value={code}>
              {languageName(code)}
            </option>
          ))}
        </select>
        <input
          aria-label="Year"
          inputMode="numeric"
          placeholder="Year"
          maxLength={4}
          value={yearText ?? ""}
          onChange={(event) => setFilter("year", event.target.value.replace(/\D/g, "") || null)}
          className={`${selectClass} w-20 placeholder:text-faint`}
        />
      </div>

      <div className="mt-10" aria-live="polite">
        {!debounced && (
          <EmptyState icon={Search} title="What are you looking for?">
            <p>
              Search your library and online catalogs. Results here add details to your library;
              media sources are chosen separately.
            </p>
          </EmptyState>
        )}
        {debounced && search.isPending && <GridSkeleton />}
        {debounced && search.isError && (
          <ErrorState error={search.error} onRetry={() => void search.refetch()} />
        )}
        {debounced && data && !search.isError && (
          <div className={search.isPlaceholderData ? "opacity-60 transition" : "transition"}>
            <ProviderNotices providers={data.providers} />
            {noResults && (
              <EmptyState icon={Search} title="No matches">
                <p>Try different words, or remove a filter.</p>
              </EmptyState>
            )}
            {data.library.length > 0 && (
              <section aria-label="In your library" className="mb-10">
                <h2 className="mb-4 text-xl font-semibold">In your library</h2>
                <div className={gridClass}>
                  {data.library.map((item) => (
                    <MediaCard key={item.id} item={item} />
                  ))}
                </div>
              </section>
            )}
            {data.discovered.length > 0 && (
              <section aria-label="Catalog matches">
                <h2 className="text-xl font-semibold">Catalog matches</h2>
                <p className="mt-1 mb-4 text-sm text-muted">
                  Descriptions only. These have no playable source.
                </p>
                <ul className="grid gap-3 lg:grid-cols-2">
                  {data.discovered.map((result) => (
                    <ResultRow key={`${result.provider}:${result.external_id}`} result={result} />
                  ))}
                </ul>
              </section>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
