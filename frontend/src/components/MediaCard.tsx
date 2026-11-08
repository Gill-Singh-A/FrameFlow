import { Check, Info, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { useToggleMyList } from "../api/hooks";
import type { Card } from "../api/types";
import { Artwork } from "./Artwork";
import { RemoveTitleDialog } from "./RemoveTitleDialog";
import { typeLabel } from "./format";

export function ProgressBar({ fraction }: { fraction: number }) {
  return (
    <div
      role="progressbar"
      aria-label="Watch progress"
      aria-valuenow={Math.round(fraction * 100)}
      aria-valuemin={0}
      aria-valuemax={100}
      className="h-1 w-full bg-paper/20"
    >
      <div className="h-full bg-glow" style={{ width: `${fraction * 100}%` }} />
    </div>
  );
}

export function MediaCard({ item, className = "" }: { item: Card; className?: string }) {
  const toggle = useToggleMyList();
  const [removing, setRemoving] = useState(false);
  const to = `/title/${item.id}`;
  // Continue Watching names the episode: the one to resume, or the next one.
  const episode = item.episode_label
    ? `${item.is_up_next ? "Up next: " : ""}${item.episode_label}${
        item.episode_title ? ` · ${item.episode_title}` : ""
      }`
    : null;
  const subtitle = episode ?? [typeLabel(item), item.year].filter(Boolean).join(" · ");

  return (
    <article className={`group/card relative ${className}`}>
      <div className="relative aspect-[2/3] overflow-hidden rounded-lg bg-surface ring-1 ring-paper/5 transition duration-300 ease-out-soft group-hover/card:-translate-y-1 group-hover/card:ring-glow/50 group-focus-within/card:-translate-y-1 group-focus-within/card:ring-glow/50">
        <Link to={to} aria-label={`${item.title}, ${subtitle}`} className="absolute inset-0 z-10" />
        <Artwork src={item.poster_url} title={item.title} className="size-full" />

        <div className="pointer-events-none absolute inset-0 flex flex-col justify-end bg-gradient-to-t from-ink via-ink/60 to-transparent p-3 opacity-0 transition duration-200 group-hover/card:opacity-100 group-focus-within/card:opacity-100">
          <p aria-hidden className="line-clamp-2 font-display text-sm font-semibold">
            {item.title}
          </p>
          {item.genres.length > 0 && (
            <p className="mt-0.5 line-clamp-1 text-xs text-muted">
              {item.genres.slice(0, 2).join(", ")}
            </p>
          )}
          <div className="pointer-events-auto relative z-20 mt-2 flex gap-1.5">
            <button
              type="button"
              aria-pressed={item.in_my_list}
              aria-label={`${item.in_my_list ? "Remove" : "Add"} ${item.title} ${
                item.in_my_list ? "from" : "to"
              } My List`}
              disabled={toggle.isPending}
              onClick={() => toggle.mutate({ id: item.id, inList: !item.in_my_list })}
              className="grid size-8 place-items-center rounded-full bg-paper/15 backdrop-blur transition hover:bg-glow hover:text-ink"
            >
              {item.in_my_list ? (
                <Check aria-hidden className="size-4" />
              ) : (
                <Plus aria-hidden className="size-4" />
              )}
            </button>
            <Link
              to={to}
              aria-label={`More info about ${item.title}`}
              className="grid size-8 place-items-center rounded-full bg-paper/15 backdrop-blur transition hover:bg-glow hover:text-ink"
            >
              <Info aria-hidden className="size-4" />
            </Link>
            <button
              type="button"
              aria-label={`Remove ${item.title} from library`}
              onClick={() => setRemoving(true)}
              className="ml-auto grid size-8 place-items-center rounded-full bg-paper/15 backdrop-blur transition hover:bg-danger hover:text-paper"
            >
              <Trash2 aria-hidden className="size-4" />
            </button>
          </div>
        </div>

        {item.progress && (
          <div className="absolute inset-x-0 bottom-0 z-20">
            <ProgressBar fraction={item.progress.fraction} />
          </div>
        )}
      </div>
      <div className="mt-2 px-0.5">
        <h3 className="truncate font-sans text-sm font-medium">{item.title}</h3>
        <p className="truncate text-xs text-faint">{subtitle}</p>
      </div>
      <RemoveTitleDialog
        id={item.id}
        title={item.title}
        open={removing}
        onOpenChange={setRemoving}
      />
    </article>
  );
}
