import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { PlaybackSession, Source, SourceFile, Tracks } from "../src/api/types";
import { alternatives, healthLine } from "../src/features/player/SourceSwitcher";
import { continuityNote } from "../src/features/player/tracks";
import { renderAt, stubApi } from "./helpers";

const OLD = "66666666-6666-4666-8666-666666666666";
const NEW = "77777777-7777-4777-8777-777777777777";
const MEDIA = "11111111-1111-4111-8111-111111111111";

const file = (overrides: Partial<SourceFile> = {}): SourceFile => ({
  index: 0,
  path: "Reel/Reel.mp4",
  size_bytes: 50_000_000,
  media_kind: "video",
  season: null,
  episode: null,
  episode_id: null,
  is_selected: false,
  content_type: "video/mp4",
  playability: "direct",
  ...overrides,
});

const source = (id: string, overrides: Partial<Source> = {}): Source => ({
  id,
  media_id: MEDIA,
  media_title: "Reel",
  provider_id: "user",
  provider_name: "You",
  kind: "torrent_file",
  display_name: `Release ${id.slice(0, 1)}`,
  info_hash: id.padEnd(40, "0").slice(0, 40),
  authorization_state: "user_supplied",
  rights_confirmation_at: "2026-11-03T00:00:00",
  rights_statement: null,
  rights_url: null,
  availability_status: "ready",
  status_message: null,
  total_size_bytes: 50_000_000,
  file_count: 1,
  hidden_file_count: 0,
  metadata_match_confidence: 1,
  health: {
    active: false,
    downloading: false,
    download_progress: null,
    last_status: "closed",
    last_played_at: "2026-11-03T00:00:00",
    download_rate: 600_000,
    peers: 3,
    message: null,
  },
  files: [file()],
  created_at: "2026-11-03T00:00:00",
  ...overrides,
});

const A = "a0000000-0000-4000-8000-000000000000";
const B = "b0000000-0000-4000-8000-000000000000";

const session = (id: string, src: string, overrides: Partial<PlaybackSession> = {}) => ({
  id,
  token: `tok-${id.slice(0, 1)}`,
  stream_url: `/api/v1/playback/sessions/${id}/stream?token=tok-${id.slice(0, 1)}`,
  media_id: MEDIA,
  episode_id: null,
  source_id: src,
  source_name: `Release ${src.slice(0, 1)}`,
  file_name: "Reel.mp4",
  media_title: "Reel",
  content_type: "video/mp4",
  playability: "direct" as const,
  status: "ready" as const,
  message: null,
  size_bytes: 50_000_000,
  duration_seconds: 90,
  resume_position_seconds: null,
  buffer: {
    buffered_bytes: 1,
    buffered_seconds: 1,
    startup_bytes: 1,
    startup_progress: 1,
    downloaded_spans: [],
  },
  network: { peers: 2, seeds: 1, download_rate: 500_000, upload_rate: 0, downloaded_bytes: 1 },
  delivery: {
    mode: "direct" as const,
    state: "direct" as const,
    message: null,
    profile: null,
    audio_stream: null,
    generation: 0,
    playlist_url: null,
    converting: null,
    converted_until_seconds: null,
  },
  started_at: "2026-11-03T00:00:00Z",
  ...overrides,
});

const tracks = (overrides: Partial<Tracks> = {}): Tracks => ({
  probe: "ready",
  duration_seconds: 90,
  container: "mov,mp4",
  video: { codec: "h264", width: 640, height: 360, frame_rate: 24 },
  audio: [{ index: 1, codec: "aac", language: "eng", title: null, channels: 2, default: true }],
  audio_switching: "single",
  subtitles: [],
  direct_play: { mime: 'video/mp4; codecs="avc1.64001e, mp4a.40.2"', reason: null },
  conversion_available: true,
  qualities: [{ id: "480p", label: "480p", height: 480 }],
  ...overrides,
});

const sources = (...items: Source[]) => ({
  body: { items, total: items.length, page: 1, page_size: 100 },
});

describe("alternatives", () => {
  it("offers only other usable sources for the same episode", () => {
    const current = session(OLD, A, { episode_id: "e1" });
    const options = alternatives(
      [
        source(A, { files: [file({ episode_id: "e1" })] }),
        source(B, { files: [file({ episode_id: "e1" }), file({ index: 1, episode_id: "e2" })] }),
        source("c0000000-0000-4000-8000-000000000000", {
          authorization_state: "unverified",
          files: [file({ episode_id: "e1" })],
        }),
        source("d0000000-0000-4000-8000-000000000000", { files: [file({ episode_id: "e2" })] }),
        source("e0000000-0000-4000-8000-000000000000", {
          files: [file({ episode_id: "e1", playability: "needs_transcode" })],
        }),
      ],
      current,
    );
    // A file that needs conversion is still an alternative: it plays converted.
    expect(options.map((o) => [o.source.id, o.file.index])).toEqual([
      [B, 0],
      ["e0000000-0000-4000-8000-000000000000", 0],
    ]);
  });

  it("describes health from real playback only", () => {
    expect(healthLine(source(A))).toMatch(/586 KB\/s from 3 peers/);
    expect(healthLine(source(A, { health: { ...source(A).health, last_status: null } }))).toBe(
      "Not played yet",
    );
    expect(
      healthLine(
        source(A, {
          health: { ...source(A).health, download_rate: 0, message: "No peers responded." },
        }),
      ),
    ).toBe("No peers responded.");
  });

  it("warns honestly about continuity", () => {
    const before = { duration: 90, frameRate: 24 };
    expect(continuityNote(before, tracks(), "B")).toBe("Switched to B.");
    expect(continuityNote(before, tracks({ duration_seconds: 95 }), "B")).toMatch(
      /5s longer, so the scene may not line up/,
    );
    expect(
      continuityNote(
        before,
        tracks({ video: { codec: "h264", width: 1, height: 1, frame_rate: 25 } }),
        "B",
      ),
    ).toMatch(/frame rate differs/);
    expect(continuityNote(before, null, "B")).toMatch(/isn't known yet/);
  });
});

function openOld(extra: Record<string, unknown> = {}) {
  sessionStorage.setItem(`frameflow.playback.${OLD}`, "tok-6");
  return stubApi({
    [`GET /playback/sessions/${OLD}`]: { body: session(OLD, A) },
    [`GET /playback/sessions/${OLD}/tracks`]: { body: tracks() },
    "GET /sources": sources(source(A), source(B)),
    [`POST /playback/sessions/${OLD}/progress`]: { body: { is_watched: false } },
    [`POST /playback/sessions/${OLD}/seek`]: { status: 204 },
    [`DELETE /playback/sessions/${OLD}`]: { status: 204 },
    ...extra,
  });
}

async function playing() {
  const video = (await screen.findByLabelText("Reel")) as HTMLVideoElement;
  await waitFor(() => expect(video.getAttribute("src")).toContain(OLD));
  return video;
}

describe("Switching sources in the player", () => {
  it("switches at the current time, then hands over and stops the old session", async () => {
    const calls = openOld({
      [`POST /playback/sessions/${OLD}/switch-source`]: {
        status: 201,
        body: session(NEW, B, { status: "buffering", resume_position_seconds: 41 }),
      },
      [`GET /playback/sessions/${NEW}`]: {
        body: session(NEW, B, { resume_position_seconds: 41 }),
      },
      [`GET /playback/sessions/${NEW}/tracks`]: { body: tracks({ duration_seconds: 97 }) },
    });
    renderAt(`/watch/${OLD}`);
    const video = await playing();
    video.currentTime = 41;
    Object.defineProperty(video, "duration", { configurable: true, value: 90 });

    await userEvent.click(screen.getByRole("button", { name: "Sources" }));
    const menu = screen.getByRole("dialog", { name: "Choose a source" });
    expect(within(menu).getByText(/Playing: Release a/)).toBeVisible();
    await userEvent.click(within(menu).getByRole("button", { name: /Release b/ }));

    await waitFor(() =>
      expect(calls.find((c) => c.key.endsWith("/switch-source"))?.body).toEqual({
        source_id: B,
        file_index: 0,
        position_seconds: 41,
      }),
    );
    await waitFor(() => expect(screen.getByLabelText("Reel").getAttribute("src")).toContain(NEW), {
      timeout: 5000,
    });
    const next = screen.getByLabelText("Reel") as HTMLVideoElement;
    await waitFor(() => expect(next.getAttribute("src")).toContain(NEW), { timeout: 5000 });
    expect(next.currentTime).toBe(41);
    expect(await screen.findByText(/7s longer, so the scene may not line up/)).toBeVisible();
    await waitFor(() =>
      expect(calls.some((c) => c.key === `DELETE /playback/sessions/${OLD}`)).toBe(true),
    );
  });

  it("keeps the current source when the new one fails", async () => {
    const calls = openOld({
      [`POST /playback/sessions/${OLD}/switch-source`]: {
        status: 201,
        body: session(NEW, B, { status: "buffering" }),
      },
      [`GET /playback/sessions/${NEW}`]: {
        body: session(NEW, B, { status: "unavailable", message: "No peers are sharing it." }),
      },
      [`DELETE /playback/sessions/${NEW}`]: { status: 204 },
    });
    renderAt(`/watch/${OLD}`);
    const video = await playing();
    await userEvent.click(screen.getByRole("button", { name: "Sources" }));
    await userEvent.click(screen.getByRole("button", { name: /Release b/ }));
    expect(
      await screen.findByText(/isn't sending data.*Still playing the previous source/),
    ).toBeVisible();
    await waitFor(() =>
      expect(calls.some((c) => c.key === `DELETE /playback/sessions/${NEW}`)).toBe(true),
    );
    expect(calls.some((c) => c.key === `DELETE /playback/sessions/${OLD}`)).toBe(false);
    expect(video.getAttribute("src")).toContain(OLD);
  });

  it("explains a refused switch", async () => {
    openOld({
      [`POST /playback/sessions/${OLD}/switch-source`]: {
        status: 422,
        body: { error: { code: "switch_mismatch", message: "That file is a different episode." } },
      },
    });
    renderAt(`/watch/${OLD}`);
    await playing();
    await userEvent.click(screen.getByRole("button", { name: "Sources" }));
    await userEvent.click(screen.getByRole("button", { name: /Release b/ }));
    expect(await screen.findByText("That file is a different episode.")).toBeVisible();
  });

  it("offers other sources when a session cannot start", async () => {
    sessionStorage.setItem(`frameflow.playback.${OLD}`, "tok-6");
    const calls = stubApi({
      [`GET /playback/sessions/${OLD}`]: {
        body: session(OLD, A, { status: "unavailable", message: "No peers are sharing it." }),
      },
      "GET /sources": sources(source(A), source(B)),
      "POST /playback/sessions": { status: 201, body: session(NEW, B) },
      [`GET /playback/sessions/${NEW}`]: { body: session(NEW, B) },
      [`GET /playback/sessions/${NEW}/tracks`]: { body: tracks() },
      [`DELETE /playback/sessions/${OLD}`]: { status: 204 },
    });
    renderAt(`/watch/${OLD}`);
    const problem = await screen.findByRole("alert");
    expect(problem).toHaveTextContent("No peers are sharing it.");
    await userEvent.click(within(problem).getByRole("button", { name: /Release b/ }));
    await waitFor(() =>
      expect(calls.find((c) => c.key === "POST /playback/sessions")?.body).toEqual({
        source_id: B,
        file_index: 0,
      }),
    );
    expect(await screen.findByText("Playing Release b.")).toBeVisible();
  });
});

describe("Subtitles and audio", () => {
  it("lists tracks, explains unusable ones, and renders <track>", async () => {
    openOld({
      [`GET /playback/sessions/${OLD}/tracks`]: {
        body: tracks({
          audio: [
            { index: 1, codec: "aac", language: "eng", title: null, channels: 2, default: true },
            {
              index: 2,
              codec: "aac",
              language: "fra",
              title: "Commentary",
              channels: 2,
              default: false,
            },
          ],
          audio_switching: "conversion",
          subtitles: [
            {
              id: "abcdef012345",
              kind: "external",
              language: "en",
              label: "English",
              available: true,
              requires_conversion: false,
              url: `/api/v1/playback/sessions/${OLD}/subtitles/abcdef012345.vtt?token=t`,
              reason: null,
            },
            {
              id: "embedded-3",
              kind: "embedded",
              language: "ger",
              label: "German",
              available: false,
              requires_conversion: true,
              url: null,
              reason: "Image-based subtitles can't be shown in the browser.",
            },
          ],
        }),
      },
    });
    renderAt(`/watch/${OLD}`);
    const video = await playing();
    await waitFor(() => expect(video.querySelector("track")).not.toBeNull());
    const track = video.querySelector("track") as HTMLTrackElement;
    expect(track.getAttribute("src")).toContain("abcdef012345.vtt");
    expect(track.getAttribute("srclang")).toBe("en");

    await userEvent.click(screen.getByRole("button", { name: "Subtitles and audio" }));
    const menu = screen.getByRole("dialog", { name: "Subtitles and audio" });
    const subtitleGroup = within(menu).getByRole("radiogroup", { name: "Subtitle track" });
    expect(within(subtitleGroup).getByRole("radio", { name: /English/ })).toBeEnabled();
    expect(within(subtitleGroup).getByRole("radio", { name: /German/ })).toBeDisabled();
    expect(within(menu).getByText(/Image-based subtitles/)).toBeVisible();
    expect(within(menu).getByText("Commentary", { exact: false })).toBeVisible();
    expect(within(menu).getByText(/choosing another one switches to/)).toBeVisible();

    await userEvent.click(within(subtitleGroup).getByRole("radio", { name: /English/ }));
    expect(within(menu).getByText("+0.00s".replace("+", ""))).toBeVisible();
    await userEvent.click(within(menu).getByRole("button", { name: "Show subtitles later" }));
    expect(within(menu).getByText("+0.25s")).toBeVisible();
    await userEvent.click(within(menu).getByRole("radio", { name: "large" }));
    expect(video).toHaveClass("cues-large");
    fireEvent.keyDown(window, { key: "Escape" });
  });
});
