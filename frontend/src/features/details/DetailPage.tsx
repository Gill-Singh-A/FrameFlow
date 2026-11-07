import { Clapperboard, PencilLine, Star, Trash2 } from "lucide-react";
import { useState } from "react";
import { useNavigate, useParams } from "react-router";
import { ApiError } from "../../api/client";
import { useMedia, useRemoveMedia, useSources } from "../../api/hooks";
import type { Credit, MediaDetail } from "../../api/types";
import { Artwork } from "../../components/Artwork";
import { Button, LinkButton } from "../../components/Button";
import { ProgressBar } from "../../components/MediaCard";
import { Modal } from "../../components/Modal";
import { MyListButton } from "../../components/MyListButton";
import { ErrorState, EmptyState } from "../../components/States";
import { languageName, longDate, runtime, typeLabel } from "../../components/format";
import { PlayButton } from "../player/PlayButton";
import { episodeTarget, movieTarget, needsConversion } from "../player/playback";
import { SourcesPanel } from "../sources/SourcesPanel";
import { MatchDialog } from "./MatchDialog";
import { SeasonPanel } from "./SeasonPanel";

function DetailSkeleton() {
  return (
    <div aria-busy aria-label="Loading" data-testid="detail-skeleton">
      <div className="skeleton h-[55svh] w-full" />
      <div className="mx-auto -mt-32 max-w-6xl px-4 md:px-10">
        <div className="skeleton h-12 w-2/3 rounded-lg" />
        <div className="skeleton mt-4 h-24 w-full rounded-lg" />
      </div>
    </div>
  );
}

function People({ credits }: { credits: Credit[] }) {
  const cast = credits.filter((c) => c.role === "cast").slice(0, 12);
  const crew = credits.filter((c) => c.role === "crew").slice(0, 8);
  if (cast.length === 0 && crew.length === 0) return null;
  return (
    <section aria-label="Cast and crew" className="grid gap-6 sm:grid-cols-2">
      {cast.length > 0 && (
        <div>
          <h2 className="mb-2 text-lg font-semibold">Cast</h2>
          <ul className="space-y-1 text-sm">
            {cast.map((person) => (
              <li key={`${person.name}-${person.character}`}>
                {person.name}
                {person.character && <span className="text-faint"> as {person.character}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
      {crew.length > 0 && (
        <div>
          <h2 className="mb-2 text-lg font-semibold">Crew</h2>
          <ul className="space-y-1 text-sm">
            {crew.map((person) => (
              <li key={`${person.name}-${person.job}`}>
                {person.name}
                {person.job && <span className="text-faint"> · {person.job}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

function RemoveDialog({
  item,
  open,
  onOpenChange,
}: {
  item: MediaDetail;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const remove = useRemoveMedia();
  const navigate = useNavigate();
  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title={`Remove ${item.title}?`}
      description="This deletes its details, My List entry, and watch progress from Lantern. It can't be undone."
    >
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
            remove.mutate(item.id, { onSuccess: () => void navigate("/", { replace: true }) })
          }
        >
          Remove from library
        </Button>
      </div>
    </Modal>
  );
}

function Detail({ item }: { item: MediaDetail }) {
  const [matching, setMatching] = useState(false);
  const [removing, setRemoving] = useState(false);
  const sources = useSources(item.id).data?.items ?? [];
  const upNext = item.media_type === "series" ? item.up_next : null;
  const target =
    item.media_type === "series"
      ? upNext
        ? episodeTarget(sources, upNext.episode_id)
        : null
      : movieTarget(sources);
  const resuming =
    item.media_type === "series"
      ? Boolean(upNext?.resume)
      : (item.progress?.position_seconds ?? 0) > 5;
  const playLabel = upNext
    ? `${resuming ? "Resume" : "Play"} ${upNext.label}${upNext.title ? `: ${upNext.title}` : ""}`
    : `${resuming ? "Resume" : "Play"} ${item.title}`;
  const numberedSeasons = item.seasons.filter((s) => s.season_number > 0).length;
  const facts = [
    typeLabel(item),
    item.year,
    runtime(item.runtime_seconds),
    item.age_rating,
    numberedSeasons > 0 ? `${numberedSeasons} season${numberedSeasons === 1 ? "" : "s"}` : null,
  ].filter(Boolean);
  const originalTitle =
    item.original_title && item.original_title !== item.title ? item.original_title : null;

  return (
    <>
      <div className="relative h-[55svh] min-h-80 overflow-hidden">
        <Artwork
          src={item.backdrop_url ?? item.poster_url}
          title={item.title}
          eager
          className="absolute inset-0 size-full"
        />
        <div className="absolute inset-0 bg-gradient-to-t from-ink via-ink/50 to-ink/30" />
      </div>

      <div className="rise relative mx-auto -mt-44 max-w-6xl space-y-10 px-4 pb-16 md:px-10">
        <div className="flex flex-col gap-6 md:flex-row md:items-end">
          <Artwork
            src={item.poster_url}
            title={item.title}
            alt={`${item.title} poster`}
            className="aspect-[2/3] w-40 shrink-0 rounded-xl shadow-2xl ring-1 ring-paper/10 md:w-56"
          />
          <div className="min-w-0 space-y-3">
            <h1 className="text-4xl font-bold tracking-tight text-balance md:text-5xl">
              {item.title}
            </h1>
            {originalTitle && <p className="text-sm text-faint">{originalTitle}</p>}
            <p className="flex flex-wrap gap-x-3 gap-y-1 text-sm text-muted">
              {facts.map((fact) => (
                <span key={fact}>{fact}</span>
              ))}
            </p>
            {item.rating && (
              <p className="flex items-center gap-1.5 text-sm">
                <Star aria-hidden className="size-4 fill-glow text-glow" />
                {item.rating.value.toFixed(1)}/{item.rating.scale}
                <span className="text-faint">{item.rating.source}</span>
              </p>
            )}
            {item.genres.length > 0 && (
              <ul className="flex flex-wrap gap-2">
                {item.genres.map((genre) => (
                  <li key={genre}>
                    <LinkButton
                      variant="ghost"
                      to={`/genre/${encodeURIComponent(genre)}`}
                      className="bg-paper/5 !px-3 !py-1 !text-xs !font-medium"
                    >
                      {genre}
                    </LinkButton>
                  </li>
                ))}
              </ul>
            )}
            <div className="flex flex-wrap items-start gap-2 pt-1">
              {target && (
                <PlayButton
                  target={target}
                  resume={resuming}
                  label={playLabel}
                  caption={upNext ? upNext.label : undefined}
                />
              )}
              <MyListButton id={item.id} inList={item.in_my_list} title={item.title} />
              <Button variant="ghost" onClick={() => setMatching(true)}>
                <PencilLine aria-hidden className="size-4" /> Fix match
              </Button>
              <Button variant="ghost" onClick={() => setRemoving(true)}>
                <Trash2 aria-hidden className="size-4" /> Remove
              </Button>
            </div>
          </div>
        </div>

        {upNext && !target && (
          <p className="text-sm text-muted">
            Up next is {upNext.label}
            {upNext.title ? `: ${upNext.title}` : ""}. No source has it yet.
          </p>
        )}
        {target && needsConversion(target) && (
          <p className="text-sm text-muted">
            This browser can't play the file directly, so Lantern converts it while you watch.
          </p>
        )}
        {item.progress && (
          <div className="max-w-md">
            <ProgressBar fraction={item.progress.fraction} />
          </div>
        )}

        {item.overview && (
          <p className="max-w-3xl text-lg leading-relaxed text-paper/90">{item.overview}</p>
        )}

        <SourcesPanel mediaId={item.id} />

        {item.media_type === "series" && <SeasonPanel seasons={item.seasons} sources={sources} />}

        <People credits={item.credits} />

        <dl className="grid gap-x-8 gap-y-3 text-sm sm:grid-cols-2 lg:grid-cols-3">
          {item.release_date && (
            <div>
              <dt className="text-faint">Released</dt>
              <dd>{longDate(item.release_date)}</dd>
            </div>
          )}
          {item.languages.length > 0 && (
            <div>
              <dt className="text-faint">Languages</dt>
              <dd>{item.languages.map((code) => languageName(code)).join(", ")}</dd>
            </div>
          )}
          {item.metadata.confidence !== null && (
            <div>
              <dt className="text-faint">Metadata match</dt>
              <dd>
                {item.metadata.confidence >= 1
                  ? "Chosen by you"
                  : `${Math.round(item.metadata.confidence * 100)}% confidence`}
              </dd>
            </div>
          )}
        </dl>

        {item.metadata.attribution && (
          <p className="text-xs text-faint">{item.metadata.attribution}</p>
        )}
      </div>

      <MatchDialog item={item} open={matching} onOpenChange={setMatching} />
      <RemoveDialog item={item} open={removing} onOpenChange={setRemoving} />
    </>
  );
}

export function DetailPage() {
  const { id = "" } = useParams();
  const { data, error, isPending, refetch } = useMedia(id);

  if (isPending) return <DetailSkeleton />;
  if (error) {
    const missing = error instanceof ApiError && (error.status === 404 || error.status === 422);
    return (
      <div className="pt-24">
        {missing ? (
          <EmptyState icon={Clapperboard} title="This title isn't in your library">
            <LinkButton to="/">Back to Home</LinkButton>
          </EmptyState>
        ) : (
          <ErrorState error={error} onRetry={() => void refetch()} />
        )}
      </div>
    );
  }
  return <Detail key={data.id} item={data} />;
}
