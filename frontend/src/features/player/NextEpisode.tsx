import { useQuery } from "@tanstack/react-query";
import { Play, X } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../../api/client";
import type { NextEpisode, PlaybackSession } from "../../api/types";
import { Button } from "../../components/Button";

/**
 * Seconds before the end at which the card appears: 30 for a full episode, less for a
 * short one so it doesn't cover most of it. Credits are not detected.
 */
export function nextUpLead(duration: number): number {
  return Math.min(30, Math.max(duration * 0.15, 5));
}

export function useNextEpisode(session: PlaybackSession | undefined) {
  return useQuery({
    queryKey: ["next-episode", session?.id],
    enabled: Boolean(session?.episode_id),
    queryFn: ({ signal }) =>
      api<NextEpisode | null>(`/playback/sessions/${session?.id}/next-episode`, {
        signal,
        headers: { "X-Playback-Token": session?.token ?? "" },
      }),
    staleTime: Infinity,
    retry: false,
  });
}

export function NextEpisodeCard({
  next,
  ended,
  countdown,
  onPlay,
  onCancel,
}: {
  next: NextEpisode;
  ended: boolean;
  /** Seconds to count down after the episode ends; 0 waits for a click. */
  countdown: number;
  onPlay: () => void;
  onCancel: () => void;
}) {
  const [left, setLeft] = useState(countdown);
  const counting = ended && countdown > 0 && next.available;

  useEffect(() => {
    if (!counting) return;
    if (left <= 0) {
      onPlay();
      return;
    }
    const timer = window.setTimeout(() => setLeft((value) => value - 1), 1000);
    return () => window.clearTimeout(timer);
  }, [counting, left, onPlay]);

  const name = next.title ? `${next.label} · ${next.title}` : next.label;
  return (
    <aside
      aria-label="Next episode"
      className="absolute right-4 bottom-28 z-10 w-[min(22rem,calc(100vw-2rem))] rounded-xl bg-ink/95 p-4 ring-1 ring-line"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-xs tracking-wide text-faint uppercase">Next episode</p>
          <p className="truncate font-display font-semibold">{name}</p>
        </div>
        <button type="button" aria-label="Cancel next episode" onClick={onCancel}>
          <X aria-hidden className="size-4" />
        </button>
      </div>
      {next.available ? (
        <div className="mt-3 flex items-center gap-3">
          <Button variant="primary" onClick={onPlay}>
            <Play aria-hidden className="size-4 fill-current" /> Play next
          </Button>
          {counting && (
            <span role="timer" aria-live="polite" className="text-sm text-muted">
              Starting in {left}s
            </span>
          )}
        </div>
      ) : (
        <p className="mt-2 text-sm text-muted">
          No source has this episode yet. Add one from the title page.
        </p>
      )}
    </aside>
  );
}
