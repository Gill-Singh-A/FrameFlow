import { Check } from "lucide-react";
import { useState } from "react";
import type { Season, Source } from "../../api/types";
import { PlayButton } from "../player/PlayButton";
import { episodeTarget } from "../player/playback";
import { Artwork } from "../../components/Artwork";
import { ProgressBar } from "../../components/MediaCard";
import { longDate, runtime } from "../../components/format";

export function SeasonPanel({ seasons, sources }: { seasons: Season[]; sources: Source[] }) {
  // Specials (season 0) are listed last, and only open first if there is nothing else.
  const ordered = [
    ...seasons.filter((s) => s.season_number > 0),
    ...seasons.filter((s) => s.season_number === 0),
  ];
  const [selectedId, setSelectedId] = useState(ordered[0]?.id);
  const season = ordered.find((s) => s.id === selectedId) ?? ordered[0];

  if (!season) {
    return (
      <p className="text-sm text-muted">The metadata source lists no seasons for this title.</p>
    );
  }

  return (
    <section aria-label="Seasons and episodes">
      <div className="mb-4 flex items-center justify-between gap-4">
        <h2 className="text-2xl font-semibold">Episodes</h2>
        {ordered.length > 1 && (
          <select
            aria-label="Season"
            value={season.id}
            onChange={(event) => setSelectedId(event.target.value)}
            className="rounded-lg bg-surface px-3 py-2 text-sm ring-1 ring-line outline-none focus-visible:ring-glow"
          >
            {ordered.map((s) => (
              <option key={s.id} value={s.id}>
                {s.season_number === 0 ? "Specials" : `Season ${s.season_number}`}
              </option>
            ))}
          </select>
        )}
      </div>
      {season.overview && <p className="mb-4 max-w-3xl text-sm text-muted">{season.overview}</p>}
      {season.episodes.length === 0 && (
        <p className="text-sm text-muted">No episodes are listed for this season.</p>
      )}
      <ol className="divide-y divide-line">
        {season.episodes.map((episode) => {
          const target = episodeTarget(sources, episode.id);
          const name = episode.title ?? `Episode ${episode.episode_number}`;
          const resuming = (episode.progress?.position_seconds ?? 0) > 5 && !episode.is_watched;
          const meta = [runtime(episode.runtime_seconds), longDate(episode.air_date)].filter(
            Boolean,
          );
          return (
            <li key={episode.id} className="flex gap-4 py-4">
              <span className="w-6 shrink-0 pt-1 text-center font-display text-lg text-faint">
                {episode.episode_number}
              </span>
              <div className="relative aspect-video w-32 shrink-0 overflow-hidden rounded-md bg-surface sm:w-44">
                <Artwork
                  src={episode.still_url}
                  title={episode.title ?? `Episode ${episode.episode_number}`}
                  className="size-full"
                />
                {episode.progress && (
                  <div className="absolute inset-x-0 bottom-0">
                    <ProgressBar fraction={episode.progress.fraction} />
                  </div>
                )}
              </div>
              <div className="min-w-0 flex-1">
                <h3 className="flex items-center gap-2 font-sans font-semibold">
                  {episode.title ?? `Episode ${episode.episode_number}`}
                  {episode.is_watched && <Check aria-label="Watched" className="size-4 text-ok" />}
                </h3>
                {meta.length > 0 && <p className="text-xs text-faint">{meta.join(" · ")}</p>}
                {episode.overview && (
                  <p className="mt-1 line-clamp-2 text-sm text-muted sm:line-clamp-3">
                    {episode.overview}
                  </p>
                )}
              </div>
              {target && (
                <div className="shrink-0 self-center">
                  <PlayButton
                    compact
                    target={target}
                    resume={resuming}
                    label={`${resuming ? "Resume" : "Play"} ${name}`}
                  />
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
