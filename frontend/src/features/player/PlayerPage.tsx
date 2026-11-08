import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  Gauge,
  LoaderCircle,
  Maximize,
  Minimize,
  Pause,
  Play,
  Trash2,
  Volume2,
  VolumeX,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router";
import { ApiError, api } from "../../api/client";
import { useSettings } from "../../api/hooks";
import type { PlaybackSession } from "../../api/types";
import { Button } from "../../components/Button";
import { Modal } from "../../components/Modal";
import { bytes } from "../sources/SourceCard";
import { attachHls, canPlayDirectly } from "./hls";
import { NextEpisodeCard, nextUpLead, useNextEpisode } from "./NextEpisode";
import { clock, rate, recallToken, rememberToken, sessionCall } from "./playback";
import { type QualityChoice, QualityMenu } from "./QualityMenu";
import { type Alternative, SourceSwitcher, healthLine, useAlternatives } from "./SourceSwitcher";
import { type CueSize, SubtitleMenu } from "./SubtitleMenu";
import { useTracks } from "./tracks";

const PROGRESS_EVERY_MS = 10_000;
const HIDE_CONTROLS_MS = 3000;
const SPEEDS = [0.5, 0.75, 1, 1.25, 1.5, 2];
const VOLUME_KEY = "frameflow.volume";
// MediaError.MEDIA_ERR_SRC_NOT_SUPPORTED, without relying on the global existing.
const MEDIA_ERR_SRC_NOT_SUPPORTED = 4;
const MEDIA_ERR_NETWORK = 2;
const MEDIA_ERR_DECODE = 3;
const MAX_RECONNECTS = 3;
// How long to wait for the file's streams to be read before trying direct play anyway.
const PROBE_WAIT_MS = 5000;
const CUE_REFRESH_MS = 10_000;

interface DeliveryChange {
  mode: "direct" | "hls";
  profile?: string | null;
  audio_stream?: number | null;
}

function storedVolume(): number {
  try {
    const value = Number(localStorage.getItem(VOLUME_KEY));
    return Number.isFinite(value) && value > 0 && value <= 1 ? value : 1;
  } catch {
    return 1;
  }
}

function useSession(id: string, token: string | null) {
  return useQuery({
    queryKey: ["playback", id],
    enabled: token !== null,
    queryFn: ({ signal }) =>
      api<PlaybackSession>(`/playback/sessions/${id}`, {
        signal,
        headers: { "X-Playback-Token": token ?? "" },
      }),
    refetchInterval: (state) => (state.state.data?.status === "ready" ? 3000 : 1000),
    retry: false,
  });
}

function StartupScreen({ session }: { session: PlaybackSession | undefined }) {
  const progress = Math.round((session?.buffer.startup_progress ?? 0) * 100);
  const converting =
    session?.delivery.mode === "hls" &&
    (session.status === "ready" || session.status === "rebuffering");
  if (converting) {
    return (
      <div className="absolute inset-0 grid place-items-center">
        <div role="status" className="flex flex-col items-center gap-4 text-center">
          <LoaderCircle aria-hidden className="size-10 animate-spin text-glow" />
          <p className="font-display text-xl">Preparing conversion…</p>
          <p className="max-w-sm text-xs text-faint">
            This browser can't play the file as it is, so FrameFlow converts it while you watch.
          </p>
        </div>
      </div>
    );
  }
  return (
    <div className="absolute inset-0 grid place-items-center">
      <div role="status" className="flex flex-col items-center gap-4 text-center">
        <LoaderCircle aria-hidden className="size-10 animate-spin text-glow" />
        <p className="font-display text-xl">Getting the video ready… {progress}%</p>
        {session && (
          <p className="text-sm text-muted">
            {session.network.peers} peer{session.network.peers === 1 ? "" : "s"} ·{" "}
            {rate(session.network.download_rate)}
          </p>
        )}
        <p className="max-w-sm text-xs text-faint">
          Start time depends on how many peers share the file and how fast they are.
        </p>
      </div>
    </div>
  );
}

function Problem({
  title,
  detail,
  onBack,
  options = [],
  onTry,
}: {
  title: string;
  detail: string;
  onBack: () => void;
  options?: Alternative[];
  onTry?: (option: Alternative) => void;
}) {
  return (
    <div className="absolute inset-0 grid place-items-center bg-black/80 p-6">
      <div role="alert" className="flex max-w-md flex-col items-center gap-3 text-center">
        <h1 className="text-2xl font-semibold">{title}</h1>
        <p className="text-muted">{detail}</p>
        <Button onClick={onBack}>
          <ArrowLeft aria-hidden className="size-4" /> Back
        </Button>
        {options.length > 0 && onTry && (
          <div className="mt-2 w-full space-y-2">
            <p className="text-sm text-muted">Try another source:</p>
            {options.map((option) => (
              <button
                key={option.source.id}
                type="button"
                onClick={() => onTry(option)}
                className="block w-full rounded-lg bg-raised p-2 text-left text-sm hover:ring-1 hover:ring-glow"
              >
                <span className="block truncate font-medium">{option.source.display_name}</span>
                <span className="block truncate text-xs text-faint">
                  {healthLine(option.source)}
                </span>
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function Stats({ session }: { session: PlaybackSession }) {
  const rows: [string, string][] = [
    ["Status", session.status],
    ["Buffer ahead", `${session.buffer.buffered_seconds.toFixed(1)} s`],
    ["Download", rate(session.network.download_rate)],
    ["Peers", `${session.network.peers} (${session.network.seeds} seeds)`],
    [
      "Downloaded",
      `${bytes(session.network.downloaded_bytes) ?? "0 B"} of ${bytes(session.size_bytes) ?? "?"}`,
    ],
    ["File", session.file_name],
    ["Source", session.source_name],
    [
      "Mode",
      session.delivery.mode === "hls"
        ? `Converted ${session.delivery.profile ?? ""}${
            session.delivery.converted_until_seconds !== null
              ? `, ready to ${clock(session.delivery.converted_until_seconds)}`
              : ""
          }${session.delivery.converting === "paused" ? " (paused, far enough ahead)" : ""}`
        : "Direct play",
    ],
  ];
  return (
    <dl
      aria-label="Playback statistics"
      className="absolute top-20 left-4 grid max-w-[calc(100vw-2rem)] grid-cols-[auto_minmax(0,16rem)] gap-x-4 gap-y-1 rounded-lg bg-ink/85 p-4 font-mono text-xs"
    >
      {rows.map(([label, value]) => (
        <div key={label} className="contents">
          <dt className="text-faint">{label}</dt>
          <dd className="truncate">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

const iconButton = "rounded-full p-2 transition hover:bg-paper/15";

export function PlayerPage() {
  const { id = "" } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const state = location.state as { token?: string; notice?: string } | null;
  const token = state?.token ?? recallToken(id);
  const session = useSession(id, token);
  const queryClient = useQueryClient();
  const data = session.data;

  const video = useRef<HTMLVideoElement>(null);
  const shell = useRef<HTMLDivElement>(null);
  const lastReport = useRef(0);
  const stopped = useRef(false);
  const hideTimer = useRef<number | undefined>(undefined);
  const [attachedKey, setAttachedKey] = useState<string | null>(null);
  const attached = attachedKey !== null;
  const detachRef = useRef<(() => void) | null>(null);
  const attachRun = useRef(0);
  const resumeAt = useRef<number | null>(null);
  const negotiated = useRef(false);
  const startingNext = useRef(false);
  const [ended, setEnded] = useState(false);
  const [nextDismissed, setNextDismissed] = useState(false);
  const [cueVersion, setCueVersion] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [waiting, setWaiting] = useState(false);
  const [time, setTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [buffered, setBuffered] = useState(0);
  const [volume, setVolume] = useState(storedVolume);
  const [muted, setMuted] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [fullscreen, setFullscreen] = useState(false);
  const [controlsVisible, setControlsVisible] = useState(true);
  const [stats, setStats] = useState(false);
  const [mediaError, setMediaError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [reconnecting, setReconnecting] = useState(false);
  const reconnects = useRef(0);
  const lastGoodTime = useRef(0);
  const [notice, setNotice] = useState<string | null>(state?.notice ?? null);
  const [subtitle, setSubtitle] = useState<string | null>(null);
  const [cueDelay, setCueDelay] = useState(0);
  const [cueSize, setCueSize] = useState<CueSize>("medium");
  const cueTimes = useRef(new WeakMap<TextTrackCue, [number, number]>());
  const ready = data?.status === "ready" || data?.status === "rebuffering";
  const tracksQuery = useTracks(id, token, ready);
  const tracks = tracksQuery.data;
  const [probeWaitOver, setProbeWaitOver] = useState(false);
  const probeSettled =
    tracks?.probe === "ready" || tracks?.probe === "failed" || tracksQuery.isError || probeWaitOver;
  const options = useAlternatives(data);
  const nextEpisode = useNextEpisode(data).data;
  const countdown = useSettings().data?.next_episode_countdown_seconds ?? 10;
  const converting = data?.delivery.mode === "hls";
  const selectedTrack = tracks?.subtitles.find((track) => track.id === subtitle);
  const directPossible = useMemo(
    () =>
      data?.playability === "needs_transcode"
        ? false
        : canPlayDirectly(tracks, document.createElement("video")),
    [data?.playability, tracks],
  );

  const report = useCallback(
    (force = false): Promise<unknown> => {
      const element = video.current;
      if (!element || !token || !element.src) return Promise.resolve();
      const now = Date.now();
      if (!force && now - lastReport.current < PROGRESS_EVERY_MS) return Promise.resolve();
      lastReport.current = now;
      return sessionCall(id, token, "/progress", "POST", {
        position_seconds: element.currentTime,
        duration_seconds: Number.isFinite(element.duration) ? element.duration : undefined,
      });
    },
    [id, token],
  );

  const stop = useCallback(
    (deleteData: boolean): Promise<unknown> => {
      if (stopped.current || !token) return Promise.resolve();
      stopped.current = true;
      const saved = report(true);
      void sessionCall(id, token, deleteData ? "?delete_data=true" : "", "DELETE");
      return saved;
    },
    [id, report, token],
  );

  const leave = useCallback(
    async (deleteData = false) => {
      // Wait briefly for the position to be saved, so the next page shows Resume.
      await Promise.race([stop(deleteData), new Promise((done) => setTimeout(done, 1500))]);
      await Promise.all(
        ["media", "home", "browse", "my-list"].map((key) =>
          queryClient.invalidateQueries({ queryKey: [key] }),
        ),
      );
      await navigate(data ? `/title/${data.media_id}` : "/", { replace: true });
    },
    [data, navigate, queryClient, stop],
  );

  // Leaving by any route, including the browser's Back button, ends the session.
  useEffect(
    () => () => {
      void stop(false);
    },
    [stop],
  );

  // A switch or a retry hands over to another session. This page then unmounts, and
  // its cleanup stops the session it was playing.
  const goTo = useCallback(
    (next: PlaybackSession, note: string | null) => {
      rememberToken(next.id, next.token);
      void navigate(`/watch/${next.id}`, {
        replace: true,
        state: { token: next.token, notice: note },
      });
    },
    [navigate],
  );

  const tryAlternative = useCallback(
    async (option: Alternative) => {
      try {
        const next = await api<PlaybackSession>("/playback/sessions", {
          method: "POST",
          body: JSON.stringify({
            source_id: option.source.id,
            file_index: option.file.index,
            position_seconds: lastGoodTime.current || undefined,
          }),
        });
        goTo(next, `Playing ${option.source.display_name}.`);
      } catch (error) {
        setNotice(error instanceof ApiError ? error.message : "That source could not start.");
      }
    },
    [goTo],
  );

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 8000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  const applyCues = useCallback(() => {
    const element = video.current;
    if (!element) return;
    // Some environments have no text-track support; there is nothing to apply then.
    for (const track of Array.from(element.textTracks ?? [])) {
      track.mode = track.id === subtitle ? "showing" : "disabled";
      if (track.id !== subtitle || !track.cues) continue;
      for (const cue of Array.from(track.cues)) {
        let original = cueTimes.current.get(cue);
        if (!original) {
          original = [cue.startTime, cue.endTime];
          cueTimes.current.set(cue, original);
        }
        cue.startTime = Math.max(original[0] + cueDelay, 0);
        cue.endTime = Math.max(original[1] + cueDelay, 0);
        // Lift cues above the control bar while it is showing.
        if ("line" in cue) (cue as VTTCue).line = controlsVisible ? -4 : "auto";
      }
    }
  }, [controlsVisible, cueDelay, subtitle]);

  useEffect(applyCues, [applyCues, tracks]);

  useEffect(() => {
    const onHide = () => void report(true);
    window.addEventListener("pagehide", onHide);
    return () => window.removeEventListener("pagehide", onHide);
  }, [report]);

  const changeDelivery = useCallback(
    async (body: DeliveryChange, note: string | null) => {
      const element = video.current;
      if (element && attachedKey) resumeAt.current = element.currentTime;
      try {
        const next = await api<PlaybackSession>(`/playback/sessions/${id}/delivery`, {
          method: "POST",
          headers: { "X-Playback-Token": token ?? "" },
          body: JSON.stringify(body),
        });
        queryClient.setQueryData(["playback", id], next);
        if (note) setNotice(note);
      } catch (error) {
        setNotice(error instanceof ApiError ? error.message : "That change didn't work.");
      }
    },
    [attachedKey, id, queryClient, token],
  );

  // The stream is attached only once the startup buffer is ready. A direct session
  // first asks the browser whether it can play the probed codecs; if it can't, the
  // session switches to conversion before anything is attached.
  const wantKey = !data
    ? null
    : data.delivery.mode === "hls"
      ? data.delivery.state === "ready"
        ? `hls:${data.delivery.generation}`
        : null
      : "direct";
  useEffect(() => {
    const element = video.current;
    if (!element || !data || !ready) return;
    if (data.delivery.mode === "direct" && !negotiated.current) {
      if (!probeSettled) return;
      negotiated.current = true;
      if (canPlayDirectly(tracks, element) === false && tracks?.conversion_available) {
        void changeDelivery(
          { mode: "hls" },
          "This browser can't play this file directly, so FrameFlow is converting it.",
        );
        return;
      }
    }
    if (!wantKey || wantKey === attachedKey) return;
    const at = resumeAt.current ?? data.resume_position_seconds ?? 0;
    attachRun.current += 1;
    const run = attachRun.current;
    detachRef.current?.();
    detachRef.current = null;
    // Attaching a media source is a one-time sync with the video element per delivery.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setAttachedKey(wantKey);
    lastGoodTime.current = at;
    element.volume = volume;
    if (wantKey === "direct") {
      element.src = data.stream_url;
      if (at) element.currentTime = at;
      void element.play().catch(() => setPlaying(false));
      return;
    }
    void attachHls(element, data.delivery.playlist_url ?? "", at, {
      onFatal: setMediaError,
      onStale: () => void session.refetch(),
    }).then((detach) => {
      if (attachRun.current !== run) {
        detach();
        return;
      }
      detachRef.current = detach;
      void element.play().catch(() => setPlaying(false));
    });
  }, [attachedKey, changeDelivery, data, probeSettled, ready, session, tracks, volume, wantKey]);

  // Direct play does not wait forever for the probe: the browser can simply try.
  useEffect(() => {
    if (!ready || probeWaitOver) return;
    const timer = window.setTimeout(() => setProbeWaitOver(true), PROBE_WAIT_MS);
    return () => window.clearTimeout(timer);
  }, [probeWaitOver, ready]);

  useEffect(
    () => () => {
      attachRun.current += 1;
      detachRef.current?.();
    },
    [],
  );

  // Cues from subtitles inside the file grow as conversion moves on, so reload them.
  useEffect(() => {
    if (!converting || selectedTrack?.kind !== "embedded") return;
    const timer = window.setInterval(() => setCueVersion((v) => v + 1), CUE_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [converting, selectedTrack?.kind]);

  const selectSubtitle = useCallback(
    (trackId: string | null) => {
      setSubtitle(trackId);
      const track = tracks?.subtitles.find((t) => t.id === trackId);
      if (track?.requires_conversion && data?.delivery.mode === "direct") {
        void changeDelivery(
          { mode: "hls" },
          "Switching to converted playback to show subtitles from inside the file.",
        );
      }
    },
    [changeDelivery, data?.delivery.mode, tracks],
  );

  const selectAudio = useCallback(
    (position: number) => {
      void changeDelivery(
        { mode: "hls", audio_stream: position, profile: data?.delivery.profile },
        data?.delivery.mode === "direct"
          ? "Switching to converted playback to change the audio track."
          : null,
      );
    },
    [changeDelivery, data?.delivery.mode, data?.delivery.profile],
  );

  const selectQuality = useCallback(
    (choice: QualityChoice) => {
      void changeDelivery(
        choice === "direct"
          ? { mode: "direct" }
          : { mode: "hls", profile: choice, audio_stream: data?.delivery.audio_stream },
        null,
      );
    },
    [changeDelivery, data?.delivery.audio_stream],
  );

  // The next episode starts after this session has fully stopped, so its conversion
  // slot and torrent session are free.
  const playNext = useCallback(async () => {
    if (!nextEpisode?.available || nextEpisode.source_id === null || !token) return;
    if (startingNext.current) return;
    startingNext.current = true;
    stopped.current = true;
    await report(true);
    await sessionCall(id, token, "", "DELETE");
    try {
      const next = await api<PlaybackSession>("/playback/sessions", {
        method: "POST",
        body: JSON.stringify({
          source_id: nextEpisode.source_id,
          file_index: nextEpisode.file_index,
        }),
      });
      goTo(next, `Playing ${nextEpisode.label}.`);
    } catch (error) {
      setMediaError(
        error instanceof ApiError ? error.message : "The next episode could not start.",
      );
    }
  }, [goTo, id, nextEpisode, report, token]);

  useEffect(() => {
    const onChange = () => setFullscreen(document.fullscreenElement !== null);
    document.addEventListener("fullscreenchange", onChange);
    return () => document.removeEventListener("fullscreenchange", onChange);
  }, []);

  const toggle = useCallback(() => {
    const element = video.current;
    if (!element?.src) return;
    if (element.paused) void element.play();
    else element.pause();
  }, []);

  const seekBy = useCallback((delta: number) => {
    const element = video.current;
    if (!element?.src) return;
    const end = Number.isFinite(element.duration) ? element.duration : element.currentTime;
    element.currentTime = Math.min(Math.max(element.currentTime + delta, 0), end);
  }, []);

  const changeVolume = useCallback((next: number) => {
    const value = Math.round(Math.min(Math.max(next, 0), 1) * 100) / 100;
    setVolume(value);
    if (video.current) video.current.volume = value;
    try {
      localStorage.setItem(VOLUME_KEY, String(value));
    } catch {
      // Remembering the volume is a convenience only.
    }
  }, []);

  const toggleMute = useCallback(() => {
    const element = video.current;
    if (!element) return;
    element.muted = !element.muted;
    setMuted(element.muted);
  }, []);

  const toggleFullscreen = useCallback(() => {
    if (document.fullscreenElement) void document.exitFullscreen();
    else void shell.current?.requestFullscreen?.().catch(() => undefined);
  }, []);

  const showControls = useCallback(() => {
    setControlsVisible(true);
    window.clearTimeout(hideTimer.current);
    hideTimer.current = window.setTimeout(() => {
      if (video.current && !video.current.paused) setControlsVisible(false);
    }, HIDE_CONTROLS_MS);
  }, []);

  useEffect(() => () => window.clearTimeout(hideTimer.current), []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      // Key events can target the window or document, which are not elements.
      const target = event.target;
      if (target instanceof Element && target.closest("input, select, textarea, [role=dialog]")) {
        return;
      }
      const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
      const actions: Record<string, () => void> = {
        " ": toggle,
        k: toggle,
        ArrowLeft: () => seekBy(-10),
        ArrowRight: () => seekBy(10),
        ArrowUp: () => changeVolume(volume + 0.1),
        ArrowDown: () => changeVolume(volume - 0.1),
        m: toggleMute,
        f: toggleFullscreen,
        Escape: () => setStats(false),
      };
      const action = actions[key];
      if (!action) return;
      event.preventDefault();
      action();
      showControls();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [changeVolume, seekBy, showControls, toggle, toggleFullscreen, toggleMute, volume]);

  if (!token) {
    return (
      <div className="relative h-dvh bg-black text-paper">
        <Problem
          title="This playback session has ended"
          detail="Start the title again from its page."
          onBack={() => void navigate("/")}
        />
      </div>
    );
  }

  const failed = session.error instanceof ApiError ? session.error : null;
  const starting =
    !attached &&
    (!data ||
      data.status === "buffering" ||
      data.status === "starting" ||
      (data.delivery.mode === "hls" && data.delivery.state === "preparing") ||
      ready);
  const stalled = attached && (waiting || reconnecting || data?.status === "rebuffering");
  const problem = failed
    ? { title: "This playback session has ended", detail: failed.message }
    : mediaError
      ? { title: "Playback stopped", detail: mediaError }
      : data?.status === "error"
        ? { title: "Playback failed", detail: data.message ?? "The torrent engine failed." }
        : data?.delivery.state === "failed"
          ? {
              title: "Conversion failed",
              detail: data.delivery.message ?? "FrameFlow couldn't convert this file.",
            }
          : data?.status === "unavailable" && !attached
            ? {
                title: "The video isn't arriving",
                detail: data.message ?? "The source is not sending data.",
              }
            : null;

  return (
    <div
      ref={shell}
      onMouseMove={showControls}
      className={`relative h-dvh overflow-hidden bg-black text-paper ${
        controlsVisible ? "" : "cursor-none"
      }`}
    >
      <video
        ref={video}
        aria-label={data?.media_title ?? data?.file_name ?? "Video"}
        className={`size-full cues-${cueSize}`}
        playsInline
        onClick={toggle}
        onPlay={() => {
          setPlaying(true);
          setEnded(false);
        }}
        onPause={() => {
          setPlaying(false);
          setControlsVisible(true);
          void report(true);
        }}
        onWaiting={() => setWaiting(true)}
        onPlaying={() => {
          setWaiting(false);
          setReconnecting(false);
        }}
        onCanPlay={() => setWaiting(false)}
        onSeeking={(event) =>
          void sessionCall(id, token, "/seek", "POST", {
            position_seconds: event.currentTarget.currentTime,
          })
        }
        onSeeked={() => void report(true)}
        onEnded={() => {
          setEnded(true);
          void report(true);
        }}
        onTimeUpdate={(event) => {
          const element = event.currentTarget;
          setTime(element.currentTime);
          if (!element.seeking) lastGoodTime.current = element.currentTime;
          if (reconnects.current && element.currentTime > lastGoodTime.current - 1) {
            reconnects.current = 0; // playing again, so later stalls get fresh attempts
          }
          const ranges = element.buffered;
          for (let i = 0; i < ranges.length; i += 1) {
            if (ranges.start(i) <= element.currentTime && element.currentTime <= ranges.end(i)) {
              setBuffered(ranges.end(i));
            }
          }
          void report();
        }}
        onDurationChange={(event) => {
          const value = event.currentTarget.duration;
          setDuration(Number.isFinite(value) ? value : 0);
        }}
        onRateChange={(event) => setSpeed(event.currentTarget.playbackRate)}
        onError={(event) => {
          const element = event.currentTarget;
          const code = element.error?.code;
          // A stalled swarm can end a stream early, which the browser reports as a
          // network error. Reconnect from the last good position a few times.
          if (data?.delivery.mode === "hls") return; // hls.js reports and recovers its own errors
          // The browser may still fail on codecs it claimed to play: convert instead.
          if (
            data &&
            (code === MEDIA_ERR_SRC_NOT_SUPPORTED || code === MEDIA_ERR_DECODE) &&
            tracks?.conversion_available !== false
          ) {
            void changeDelivery(
              { mode: "hls" },
              "This browser couldn't play this file directly, so FrameFlow is converting it.",
            );
            return;
          }
          if (code === MEDIA_ERR_NETWORK && reconnects.current < MAX_RECONNECTS && data) {
            reconnects.current += 1;
            setReconnecting(true);
            const resumeAt = lastGoodTime.current;
            element.src = data.stream_url;
            element.currentTime = resumeAt;
            void element.play().catch(() => setPlaying(false));
            return;
          }
          setMediaError(
            code === MEDIA_ERR_SRC_NOT_SUPPORTED
              ? "This browser can't play this file's format, and conversion is turned off."
              : "The stream failed. Going back and starting again may help.",
          );
        }}
      >
        {tracks?.subtitles
          .filter((track) => track.available && track.url)
          .filter((track) => track.kind === "external" || converting)
          .map((track) => (
            <track
              key={track.id}
              id={track.id}
              kind="subtitles"
              src={
                track.kind === "embedded"
                  ? `${track.url}&v=${cueVersion}`
                  : (track.url ?? undefined)
              }
              srcLang={track.language ?? undefined}
              label={track.label}
              onLoad={applyCues}
            />
          ))}
      </video>

      {problem && (
        <Problem
          title={problem.title}
          detail={problem.detail}
          onBack={() => void leave()}
          options={failed ? [] : options}
          onTry={(option) => void tryAlternative(option)}
        />
      )}
      {notice && (
        <div
          role="status"
          className="absolute top-20 left-1/2 z-20 max-w-[calc(100vw-2rem)] -translate-x-1/2 rounded-lg bg-ink/90 px-4 py-2 text-center text-sm ring-1 ring-line"
        >
          {notice}
        </div>
      )}
      {!problem && starting && <StartupScreen session={data} />}
      {!problem && stalled && (
        <div className="pointer-events-none absolute inset-0 grid place-items-center">
          <div role="status" className="flex flex-col items-center gap-2">
            <LoaderCircle aria-hidden className="size-12 animate-spin text-glow" />
            <span className="rounded bg-ink/70 px-2 py-1 text-sm">
              {reconnecting ? "Reconnecting" : "Buffering"}
            </span>
          </div>
        </div>
      )}
      {stats && data && <Stats session={data} />}
      {nextEpisode &&
        !nextDismissed &&
        duration > 0 &&
        (ended || duration - time <= nextUpLead(duration)) && (
          <NextEpisodeCard
            next={nextEpisode}
            ended={ended}
            countdown={countdown}
            onPlay={() => void playNext()}
            onCancel={() => setNextDismissed(true)}
          />
        )}

      <div
        className={`absolute inset-0 flex flex-col justify-between bg-gradient-to-b from-ink/70 via-transparent to-ink/80 transition-opacity duration-300 ${
          controlsVisible ? "opacity-100" : "pointer-events-none opacity-0"
        }`}
      >
        <div className="flex items-center gap-3 p-4">
          <button
            type="button"
            aria-label="Back"
            onClick={() => void leave()}
            className={iconButton}
          >
            <ArrowLeft aria-hidden className="size-6" />
          </button>
          <p className="truncate font-display text-lg">{data?.media_title ?? data?.file_name}</p>
        </div>

        <div className="space-y-2 p-4">
          <div className="relative flex h-5 items-center">
            <div aria-hidden className="pointer-events-none absolute inset-x-0 h-1 rounded-full bg-paper/10" />
            <div
              aria-hidden
              className="pointer-events-none absolute left-0 h-1 rounded-full bg-paper/40"
              style={{ width: duration ? `${Math.min(buffered / duration, 1) * 100}%` : 0 }}
            />
            <input
              type="range"
              aria-label="Seek"
              aria-valuetext={`${clock(time)} of ${clock(duration)}`}
              min={0}
              max={duration || 0}
              step={0.1}
              value={time}
              disabled={!duration}
              onChange={(event) => {
                if (video.current) video.current.currentTime = Number(event.target.value);
              }}
              className="relative w-full accent-glow"
            />
          </div>
          <div className="flex flex-wrap items-center gap-1 sm:gap-2">
            <button
              type="button"
              aria-label={playing ? "Pause" : "Play"}
              disabled={!attached}
              onClick={toggle}
              className={iconButton}
            >
              {playing ? (
                <Pause aria-hidden className="size-6 fill-current" />
              ) : (
                <Play aria-hidden className="size-6 fill-current" />
              )}
            </button>
            <button
              type="button"
              aria-label={muted ? "Unmute" : "Mute"}
              onClick={toggleMute}
              className={iconButton}
            >
              {muted || volume === 0 ? (
                <VolumeX aria-hidden className="size-5" />
              ) : (
                <Volume2 aria-hidden className="size-5" />
              )}
            </button>
            <input
              type="range"
              aria-label="Volume"
              min={0}
              max={1}
              step={0.05}
              value={muted ? 0 : volume}
              onChange={(event) => changeVolume(Number(event.target.value))}
              className="hidden w-24 accent-glow sm:block"
            />
            <span className="font-mono text-sm tabular-nums">
              {clock(time)} / {clock(duration)}
            </span>
            <div className="ml-auto flex items-center gap-1">
              <select
                aria-label="Playback speed"
                value={speed}
                onChange={(event) => {
                  if (video.current) video.current.playbackRate = Number(event.target.value);
                }}
                className="rounded bg-ink/60 px-2 py-1 text-sm"
              >
                {SPEEDS.map((value) => (
                  <option key={value} value={value}>
                    {value}×
                  </option>
                ))}
              </select>
              {data && attached && (
                <QualityMenu
                  tracks={tracks}
                  delivery={data.delivery}
                  directPossible={directPossible}
                  onChoose={selectQuality}
                />
              )}
              <SubtitleMenu
                tracks={tracks}
                delivery={data?.delivery}
                onAudio={selectAudio}
                selected={subtitle}
                onSelect={selectSubtitle}
                delay={cueDelay}
                onDelay={setCueDelay}
                size={cueSize}
                onSize={setCueSize}
              />
              {data && attached && (
                <SourceSwitcher
                  current={data}
                  options={options}
                  position={() => video.current?.currentTime ?? 0}
                  before={() => ({
                    duration: Number.isFinite(video.current?.duration ?? Number.NaN)
                      ? (video.current?.duration ?? null)
                      : null,
                    frameRate: tracks?.video?.frame_rate ?? null,
                  })}
                  onReady={goTo}
                  onFailed={setNotice}
                />
              )}
              <button
                type="button"
                aria-label="Playback statistics"
                aria-pressed={stats}
                onClick={() => setStats((on) => !on)}
                className={iconButton}
              >
                <Gauge aria-hidden className="size-5" />
              </button>
              <button
                type="button"
                aria-label="Stop and delete downloaded data"
                onClick={() => setConfirmDelete(true)}
                className={iconButton}
              >
                <Trash2 aria-hidden className="size-5" />
              </button>
              <button
                type="button"
                aria-label={fullscreen ? "Exit full screen" : "Full screen"}
                onClick={toggleFullscreen}
                className={iconButton}
              >
                {fullscreen ? (
                  <Minimize aria-hidden className="size-5" />
                ) : (
                  <Maximize aria-hidden className="size-5" />
                )}
              </button>
            </div>
          </div>
        </div>
      </div>

      <Modal
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title="Stop and delete downloaded data?"
        description="Playback stops and this file's downloaded data is removed, so watching again downloads it again. Leaving with Back keeps the data."
      >
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={() => setConfirmDelete(false)}>
            Keep watching
          </Button>
          <Button variant="danger" onClick={() => void leave(true)}>
            Stop and delete
          </Button>
        </div>
      </Modal>
    </div>
  );
}
