import { api } from "../../api/client";
import type { PlaybackSession, ProfileId, Source, SourceFile } from "../../api/types";

const TOKEN_KEY = (id: string) => `frameflow.playback.${id}`;

/** The token lives in this tab only, so a reload can rejoin the session. */
export function rememberToken(id: string, token: string): void {
  try {
    sessionStorage.setItem(TOKEN_KEY(id), token);
  } catch {
    // Private windows may refuse storage; the in-memory state still works.
  }
}

export function recallToken(id: string): string | null {
  try {
    return sessionStorage.getItem(TOKEN_KEY(id));
  } catch {
    return null;
  }
}

/** Whether the browser should open the file itself. Otherwise FrameFlow converts it. */
export function browserCanPlay(file: Pick<SourceFile, "content_type" | "playability">): boolean {
  if (file.playability === "needs_transcode") return false;
  if (file.playability === "direct") return true;
  return document.createElement("video").canPlayType(file.content_type) !== "";
}

export interface PlayTarget {
  source: Source;
  file: SourceFile;
}

function usable(source: Source): boolean {
  return (
    source.availability_status === "ready" &&
    (source.authorization_state === "user_supplied" ||
      source.authorization_state === "authorized_catalog")
  );
}

/** The best file for a title: a selected video first, then the largest. */
export function movieTarget(sources: Source[]): PlayTarget | null {
  const candidates: PlayTarget[] = [];
  for (const source of sources.filter(usable)) {
    const videos = source.files.filter((f) => f.media_kind === "video");
    const chosen =
      videos.find((f) => f.is_selected) ??
      videos.toSorted((a, b) => b.size_bytes - a.size_bytes)[0];
    if (chosen) candidates.push({ source, file: chosen });
  }
  // A file the browser plays directly wins; otherwise one that plays through conversion.
  return candidates.find((c) => browserCanPlay(c.file)) ?? candidates[0] ?? null;
}

export function episodeTarget(sources: Source[], episodeId: string): PlayTarget | null {
  const candidates: PlayTarget[] = [];
  for (const source of sources.filter(usable)) {
    const file = source.files.find((f) => f.episode_id === episodeId && f.media_kind === "video");
    if (file) candidates.push({ source, file });
  }
  return candidates.find((c) => browserCanPlay(c.file)) ?? candidates[0] ?? null;
}

export function needsConversion(target: PlayTarget): boolean {
  return !browserCanPlay(target.file);
}

export interface StartOptions {
  position_seconds?: number;
  delivery?: "auto" | "direct" | "hls";
  profile?: ProfileId | null;
}

export function startSession(
  target: PlayTarget,
  options: StartOptions = {},
): Promise<PlaybackSession> {
  return api<PlaybackSession>("/playback/sessions", {
    method: "POST",
    body: JSON.stringify({
      source_id: target.source.id,
      file_index: target.file.index,
      ...options,
    }),
  });
}

/** Calls made while the page may be closing use keepalive, so they still arrive. */
export function sessionCall(
  id: string,
  token: string,
  path: string,
  method: "POST" | "DELETE",
  body?: unknown,
): Promise<unknown> {
  return fetch(`/api/v1/playback/sessions/${id}${path}`, {
    method,
    keepalive: true,
    headers: {
      "X-Playback-Token": token,
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  }).catch(() => undefined);
}

export function clock(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
  const whole = Math.floor(seconds);
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor((whole % 3600) / 60);
  const secs = String(whole % 60).padStart(2, "0");
  return hours ? `${hours}:${String(minutes).padStart(2, "0")}:${secs}` : `${minutes}:${secs}`;
}

export function rate(bytesPerSecond: number): string {
  if (bytesPerSecond < 1024) return `${bytesPerSecond} B/s`;
  if (bytesPerSecond < 1024 ** 2) return `${(bytesPerSecond / 1024).toFixed(0)} KB/s`;
  return `${(bytesPerSecond / 1024 ** 2).toFixed(1)} MB/s`;
}
