import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import type { PlaybackSession, Tracks } from "../../api/types";

export function useTracks(id: string, token: string | null, ready: boolean) {
  return useQuery({
    queryKey: ["tracks", id],
    enabled: ready && token !== null,
    queryFn: ({ signal }) =>
      api<Tracks>(`/playback/sessions/${id}/tracks`, {
        signal,
        headers: { "X-Playback-Token": token ?? "" },
      }),
    // The probe runs once the session is ready, so poll until it has an answer.
    refetchInterval: (state) => {
      const probe = state.state.data?.probe;
      return probe === "ready" || probe === "failed" ? false : 1000;
    },
    retry: false,
  });
}

export function fetchTracks(session: PlaybackSession): Promise<Tracks> {
  return api<Tracks>(`/playback/sessions/${session.id}/tracks`, {
    headers: { "X-Playback-Token": session.token },
  });
}

/** A short, honest note on how closely a switch can keep its place. */
export function continuityNote(
  before: { duration: number | null; frameRate: number | null },
  after: Tracks | null,
  name: string,
): string {
  const notes = [`Switched to ${name}.`];
  const durationAfter = after?.duration_seconds ?? null;
  if (before.duration && durationAfter && Math.abs(before.duration - durationAfter) > 2) {
    const gap = Math.round(Math.abs(before.duration - durationAfter));
    notes.push(
      `It is ${gap}s ${durationAfter > before.duration ? "longer" : "shorter"}, so the scene may not line up exactly.`,
    );
  } else if (!durationAfter) {
    notes.push("Its length isn't known yet, so the scene may not line up exactly.");
  }
  const rateAfter = after?.video?.frame_rate ?? null;
  if (before.frameRate && rateAfter && Math.abs(before.frameRate - rateAfter) > 0.5) {
    notes.push("Its frame rate differs from the previous source.");
  }
  return notes.join(" ");
}
