import { Layers, LoaderCircle, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { ApiError, api } from "../../api/client";
import { useSources } from "../../api/hooks";
import type { PlaybackSession, Source, SourceFile } from "../../api/types";
import { bytes, rightsLabel } from "../sources/SourceCard";
import { rate, sessionCall } from "./playback";
import { continuityNote, fetchTracks } from "./tracks";

export interface Alternative {
  source: Source;
  file: SourceFile;
}

/** Other usable sources for the same title, or the same episode of a series. */
export function alternatives(sources: Source[], current: PlaybackSession): Alternative[] {
  const options: Alternative[] = [];
  for (const source of sources) {
    if (source.id === current.source_id || source.availability_status !== "ready") continue;
    if (!["authorized_catalog", "user_supplied"].includes(source.authorization_state)) continue;
    const videos = source.files.filter(
      // Files the browser can't play directly still work: they play through conversion.
      (f) => f.media_kind === "video" && f.episode_id === current.episode_id,
    );
    const file =
      videos.find((f) => f.is_selected) ??
      videos.toSorted((a, b) => b.size_bytes - a.size_bytes)[0];
    if (file) options.push({ source, file });
  }
  return options;
}

export function healthLine(source: Source): string {
  const health = source.health;
  if (health.downloading) {
    const pct = health.download_progress ?? 0;
    return `Downloading ${(pct * 100).toFixed(0)}%`;
  }
  if (health.active) return "In use now";
  if (!health.last_status) return "Not played yet";
  if (health.download_rate && health.download_rate > 0) {
    return `Last played at ${rate(health.download_rate)} from ${health.peers ?? 0} peers`;
  }
  return health.message ?? "Last attempt delivered no data";
}

const POLL_MS = 1000;
const PROBE_WAIT_MS = 4000;

type Switching =
  | { phase: "buffering"; name: string; session: PlaybackSession; progress: number }
  | { phase: "starting"; name: string };

export function useAlternatives(current: PlaybackSession | undefined) {
  const sources = useSources(current?.media_id).data?.items ?? [];
  return current ? alternatives(sources, current) : [];
}

export function SourceSwitcher({
  current,
  options,
  position,
  before,
  onReady,
  onFailed,
}: {
  current: PlaybackSession;
  options: Alternative[];
  position: () => number;
  before: () => { duration: number | null; frameRate: number | null };
  onReady: (session: PlaybackSession, note: string) => void;
  onFailed: (message: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [switching, setSwitching] = useState<Switching | null>(null);
  const cancelled = useRef(false);

  useEffect(
    () => () => {
      cancelled.current = true;
    },
    [],
  );

  const abandon = (session: PlaybackSession | null, message: string | null) => {
    if (session) void sessionCall(session.id, session.token, "", "DELETE");
    setSwitching(null);
    if (message) onFailed(message);
  };

  const start = async (option: Alternative) => {
    setOpen(false);
    cancelled.current = false;
    const name = option.source.display_name;
    setSwitching({ phase: "starting", name });
    let session: PlaybackSession;
    try {
      session = await api<PlaybackSession>(`/playback/sessions/${current.id}/switch-source`, {
        method: "POST",
        headers: { "X-Playback-Token": current.token },
        body: JSON.stringify({
          source_id: option.source.id,
          file_index: option.file.index,
          position_seconds: position(),
        }),
      });
    } catch (error) {
      abandon(null, error instanceof ApiError ? error.message : "The switch could not start.");
      return;
    }
    // Keep playing the current source until the new one has buffered.
    for (;;) {
      if (cancelled.current) return abandon(session, null);
      let status: PlaybackSession;
      try {
        status = await api<PlaybackSession>(`/playback/sessions/${session.id}`, {
          headers: { "X-Playback-Token": session.token },
        });
      } catch {
        return abandon(session, `${name} stopped responding. Still playing the previous source.`);
      }
      if (status.status === "ready") break;
      if (["unavailable", "error", "closed"].includes(status.status)) {
        return abandon(
          session,
          `${name} isn't sending data${status.message ? ` (${status.message})` : ""}. Still playing the previous source.`,
        );
      }
      setSwitching({ phase: "buffering", name, session, progress: status.buffer.startup_progress });
      await new Promise((done) => setTimeout(done, POLL_MS));
    }
    let tracks = null;
    const until = Date.now() + PROBE_WAIT_MS;
    while (Date.now() < until && !cancelled.current) {
      tracks = await fetchTracks(session).catch(() => null);
      if (!tracks || tracks.probe === "ready" || tracks.probe === "failed") break;
      await new Promise((done) => setTimeout(done, 400));
    }
    if (cancelled.current) return abandon(session, null);
    setSwitching(null);
    onReady(session, continuityNote(before(), tracks, name));
  };

  return (
    <>
      <button
        type="button"
        aria-label="Sources"
        aria-expanded={open}
        disabled={switching !== null}
        onClick={() => setOpen((value) => !value)}
        className="rounded-full p-2 transition hover:bg-paper/15 disabled:opacity-50"
      >
        <Layers aria-hidden className="size-5" />
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="Choose a source"
          className="absolute right-4 bottom-24 z-20 w-[min(26rem,calc(100vw-2rem))] space-y-2 rounded-xl bg-ink/95 p-3 ring-1 ring-line"
        >
          <div className="flex items-center justify-between">
            <p className="font-display font-semibold">Sources</p>
            <button type="button" aria-label="Close sources" onClick={() => setOpen(false)}>
              <X aria-hidden className="size-4" />
            </button>
          </div>
          <p className="truncate rounded-lg bg-glow/10 p-2 text-sm">
            Playing: {current.source_name}
          </p>
          {options.length === 0 && (
            <p className="text-sm text-muted">No other source can play this.</p>
          )}
          {options.map((option) => (
            <button
              key={option.source.id}
              type="button"
              onClick={() => void start(option)}
              className="block w-full rounded-lg bg-raised p-2 text-left text-sm hover:ring-1 hover:ring-glow"
            >
              <span className="block truncate font-medium">{option.source.display_name}</span>
              <span className="block truncate text-xs text-faint">
                {bytes(option.file.size_bytes)} · {healthLine(option.source)}
              </span>
              <span className="block truncate text-xs text-faint">
                {rightsLabel(option.source)}
              </span>
            </button>
          ))}
          <p className="text-xs text-faint">
            The current source keeps playing until the new one is ready. Different releases can
            start at slightly different points.
          </p>
        </div>
      )}

      {switching && (
        <div
          role="status"
          className="absolute top-20 left-1/2 z-20 flex -translate-x-1/2 items-center gap-3 rounded-full bg-ink/90 px-4 py-2 text-sm ring-1 ring-line"
        >
          <LoaderCircle aria-hidden className="size-4 animate-spin text-glow" />
          <span className="max-w-64 truncate">
            Switching to {switching.name}
            {switching.phase === "buffering" && ` · ${Math.round(switching.progress * 100)}%`}
          </span>
          <button
            type="button"
            className="text-muted underline hover:text-paper"
            onClick={() => {
              cancelled.current = true;
              if (switching.phase === "buffering") abandon(switching.session, null);
              else setSwitching(null);
            }}
          >
            Cancel
          </button>
        </div>
      )}
    </>
  );
}
