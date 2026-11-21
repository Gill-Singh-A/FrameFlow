import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type {
  Delivery,
  MediaDetail,
  NextEpisode,
  PlaybackSession,
  Source,
  Tracks,
} from "../src/api/types";
import { card, renderAt, stubApi } from "./helpers";

const hlsInstances = vi.hoisted(() => [] as { url: string; start: number; destroyed: boolean }[]);

vi.mock("hls.js/light", () => {
  class FakeHls {
    static isSupported = () => true;
    static Events = { ERROR: "hlsError" };
    static ErrorTypes = { MEDIA_ERROR: "media", NETWORK_ERROR: "network" };
    record: { url: string; start: number; destroyed: boolean };
    constructor(config: { startPosition: number }) {
      this.record = { url: "", start: config.startPosition, destroyed: false };
      hlsInstances.push(this.record);
    }
    on() {}
    loadSource(url: string) {
      this.record.url = url;
    }
    attachMedia(element: HTMLVideoElement) {
      element.setAttribute("src", "blob:converted");
    }
    recoverMediaError() {}
    startLoad() {}
    destroy() {
      this.record.destroyed = true;
    }
  }
  return { default: FakeHls };
});

const ID = "44444444-4444-4444-8444-444444444444";
const NEXT = "66666666-6666-4666-8666-666666666666";
const MEDIA = card().id;
const BASE = `/playback/sessions/${ID}`;

const direct: Delivery = {
  mode: "direct",
  state: "direct",
  message: null,
  profile: null,
  audio_stream: null,
  generation: 0,
  playlist_url: null,
  converting: null,
  converted_until_seconds: null,
};

const hls = (overrides: Partial<Delivery> = {}): Delivery => ({
  mode: "hls",
  state: "ready",
  message: null,
  profile: "720p",
  audio_stream: 0,
  generation: 1,
  playlist_url: `/api/v1${BASE}/master.m3u8?token=tok&g=1`,
  converting: "running",
  converted_until_seconds: 36,
  ...overrides,
});

const session = (overrides: Partial<PlaybackSession> = {}): PlaybackSession => ({
  id: ID,
  token: "tok",
  stream_url: `/api/v1${BASE}/stream?token=tok`,
  media_id: MEDIA,
  episode_id: null,
  source_id: "s",
  source_name: "Open Film",
  file_name: "film.mkv",
  media_title: "Open Film",
  content_type: "video/x-matroska",
  playability: "browser_dependent",
  status: "ready",
  message: null,
  size_bytes: 1_000_000,
  duration_seconds: 600,
  resume_position_seconds: 30,
  buffer: {
    buffered_bytes: 1,
    buffered_seconds: 1,
    startup_bytes: 1,
    startup_progress: 1,
    downloaded_spans: [],
  },
  network: { peers: 3, seeds: 1, download_rate: 2_500_000, upload_rate: 0, downloaded_bytes: 0 },
  delivery: direct,
  started_at: "2026-11-03T00:00:00Z",
  ...overrides,
});

const tracks = (overrides: Partial<Tracks> = {}): Tracks => ({
  probe: "ready",
  duration_seconds: 600,
  container: "matroska,webm",
  video: { codec: "h264", width: 1920, height: 1080, frame_rate: 24 },
  audio: [
    { index: 1, codec: "aac", language: "eng", title: null, channels: 2, default: true },
    { index: 2, codec: "aac", language: "fra", title: "Commentary", channels: 2, default: false },
  ],
  audio_switching: "conversion",
  subtitles: [
    {
      id: "embedded-0",
      kind: "embedded",
      language: "eng",
      label: "eng",
      available: true,
      requires_conversion: true,
      url: `/api/v1${BASE}/subtitles/embedded/0.vtt?token=tok`,
      reason: null,
    },
  ],
  direct_play: { mime: 'video/x-matroska; codecs="avc1.640028, mp4a.40.2"', reason: null },
  conversion_available: true,
  qualities: [
    { id: "1080p", label: "1080p", height: 1080 },
    { id: "720p", label: "720p", height: 720 },
    { id: "480p", label: "480p", height: 480 },
  ],
  ...overrides,
});

function open(body: PlaybackSession, routes: Record<string, unknown> = {}) {
  sessionStorage.setItem(`frameflow.playback.${ID}`, "tok");
  return stubApi({
    [`GET ${BASE}`]: { body },
    [`GET ${BASE}/tracks`]: { body: tracks() },
    "GET /settings": { body: { next_episode_countdown_seconds: 10 } },
    "GET /sources": { body: { items: [], total: 0, page: 1, page_size: 100 } },
    [`POST ${BASE}/progress`]: { body: { is_watched: false } },
    [`POST ${BASE}/seek`]: { status: 204 },
    [`DELETE ${BASE}`]: { status: 204 },
    ...routes,
  });
}

const video = () => screen.findByLabelText("Open Film") as Promise<HTMLVideoElement>;

interface FakeCue {
  startTime: number;
  endTime: number;
  line: number | "auto";
}

/** jsdom builds no text tracks from <track>, so stand in for them and record the modes. */
function fakeTextTracks(element: HTMLVideoElement) {
  const states = new Map<string, { mode: string; cues: FakeCue[] | null }>();
  const stateOf = (id: string) => {
    const existing = states.get(id);
    if (existing) return existing;
    const fresh = { mode: "disabled", cues: null as FakeCue[] | null };
    states.set(id, fresh);
    return fresh;
  };
  Object.defineProperty(element, "textTracks", {
    configurable: true,
    get: () =>
      Array.from(element.querySelectorAll("track")).map((node) => {
        const state = stateOf(node.id);
        return {
          id: node.id,
          get mode() {
            return state.mode;
          },
          set mode(value: string) {
            state.mode = value;
          },
          get cues() {
            return state.cues;
          },
        };
      }),
  });
  return {
    mode: (id: string) => stateOf(id).mode,
    setCues: (id: string, cues: FakeCue[]) => {
      stateOf(id).cues = cues;
    },
  };
}

/** The nth <track> in the page, so a missing one fails as itself. */
function slot(element: HTMLVideoElement, index: number): HTMLTrackElement {
  const node = element.querySelectorAll("track")[index];
  if (!node) throw new Error(`There is no track ${index}.`);
  return node;
}

beforeEach(() => {
  hlsInstances.length = 0;
  HTMLMediaElement.prototype.canPlayType = () => "probably";
});

describe("Direct play negotiation", () => {
  it("plays directly when the browser accepts the probed codecs", async () => {
    open(session());
    renderAt(`/watch/${ID}`);
    const element = await video();
    await waitFor(() => expect(element.getAttribute("src")).toContain("/stream"));
    expect(hlsInstances).toHaveLength(0);
  });

  it("converts before attaching when the browser rejects the codecs", async () => {
    HTMLMediaElement.prototype.canPlayType = () => "";
    const calls = open(session(), {
      [`POST ${BASE}/delivery`]: { body: session({ delivery: hls() }) },
    });
    renderAt(`/watch/${ID}`);
    const element = await video();
    await waitFor(() => expect(hlsInstances).toHaveLength(1));
    expect(calls.find((c) => c.key === `POST ${BASE}/delivery`)?.body).toEqual({ mode: "hls" });
    expect(element.getAttribute("src")).toBe("blob:converted"); // never the direct stream
    expect(hlsInstances[0]).toMatchObject({ url: hls().playlist_url, start: 30 });
    expect(screen.getByText(/so FrameFlow is converting it/)).toBeVisible();
  });

  it("converts when no browser can decode the file, without asking the browser", async () => {
    open(session(), {
      [`GET ${BASE}/tracks`]: {
        body: tracks({ direct_play: { mime: null, reason: "Browsers can't decode DTS audio." } }),
      },
      [`POST ${BASE}/delivery`]: { body: session({ delivery: hls() }) },
    });
    renderAt(`/watch/${ID}`);
    await video();
    await waitFor(() => expect(hlsInstances).toHaveLength(1));
  });

  it("says conversion is being prepared", async () => {
    open(session({ delivery: hls({ state: "preparing", playlist_url: null }) }));
    renderAt(`/watch/${ID}`);
    expect(await screen.findByText("Preparing conversion…")).toBeVisible();
  });

  it("explains a failed conversion", async () => {
    open(
      session({
        delivery: hls({ state: "failed", playlist_url: null, message: "Conversion failed: x" }),
      }),
    );
    renderAt(`/watch/${ID}`);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Conversion failed");
  });
});

describe("Quality, audio, and embedded subtitles", () => {
  it("changes quality and re-attaches at the same moment", async () => {
    const calls = open(session({ delivery: hls() }), {
      [`POST ${BASE}/delivery`]: {
        body: session({ delivery: hls({ profile: "480p", generation: 2 }) }),
      },
    });
    renderAt(`/watch/${ID}`);
    const element = await video();
    await waitFor(() => expect(hlsInstances).toHaveLength(1));
    Object.defineProperty(element, "currentTime", {
      configurable: true,
      value: 95,
      writable: true,
    });
    await userEvent.click(screen.getByRole("button", { name: "Quality" }));
    const menu = screen.getByRole("dialog", { name: "Quality" });
    expect(within(menu).getByRole("menuitemradio", { name: /720p/ })).toHaveAttribute(
      "aria-checked",
      "true",
    );
    await userEvent.click(within(menu).getByRole("menuitemradio", { name: /480p/ }));
    await waitFor(() => expect(hlsInstances).toHaveLength(2));
    expect(calls.find((c) => c.key === `POST ${BASE}/delivery`)?.body).toEqual({
      mode: "hls",
      profile: "480p",
      audio_stream: 0,
    });
    expect(hlsInstances[0]?.destroyed).toBe(true);
    expect(hlsInstances[1]).toMatchObject({ start: 95 });
    expect(hlsInstances[1]?.url).toContain("g=1"); // the stub returns the same URL shape
  });

  it("explains why the original can't play", async () => {
    open(session({ delivery: hls() }), {
      [`GET ${BASE}/tracks`]: {
        body: tracks({ direct_play: { mime: null, reason: "Browsers can't decode DTS audio." } }),
      },
    });
    renderAt(`/watch/${ID}`);
    await waitFor(() => expect(hlsInstances).toHaveLength(1));
    await userEvent.click(await screen.findByRole("button", { name: "Quality" }));
    const original = screen.getByRole("menuitemradio", { name: /Original/ });
    expect(original).toBeDisabled();
    expect(original).toHaveTextContent("DTS");
  });

  it("chooses another audio track through conversion", async () => {
    const calls = open(session(), {
      [`POST ${BASE}/delivery`]: { body: session({ delivery: hls({ audio_stream: 1 }) }) },
    });
    renderAt(`/watch/${ID}`);
    const element = await video();
    await waitFor(() => expect(element.getAttribute("src")).toContain("/stream"));
    await userEvent.click(screen.getByRole("button", { name: "Subtitles and audio" }));
    const audio = screen.getByRole("radiogroup", { name: "Audio track" });
    expect(within(audio).getByRole("radio", { name: /English/ })).toBeChecked();
    await userEvent.click(within(audio).getByRole("radio", { name: /French/ }));
    await waitFor(() => expect(hlsInstances).toHaveLength(1));
    expect(calls.find((c) => c.key === `POST ${BASE}/delivery`)?.body).toMatchObject({
      mode: "hls",
      audio_stream: 1,
    });
  });

  it("an embedded subtitle switches to conversion and loads its cues", async () => {
    open(session(), {
      [`POST ${BASE}/delivery`]: { body: session({ delivery: hls() }) },
    });
    renderAt(`/watch/${ID}`);
    const element = await video();
    await waitFor(() => expect(element.getAttribute("src")).toContain("/stream"));
    expect(element.querySelector("track")).toBeNull(); // nothing to load in direct play
    await userEvent.click(screen.getByRole("button", { name: "Subtitles and audio" }));
    const group = screen.getByRole("radiogroup", { name: "Subtitle track" });
    expect(within(group).getByText(/choosing it switches playback/)).toBeVisible();
    await userEvent.click(within(group).getByRole("radio", { name: /English/ }));
    await waitFor(() => expect(element.querySelector("track")).not.toBeNull());
    expect(element.querySelector("track")?.getAttribute("src")).toContain("embedded/0.vtt");
  });

  it("loads fresher cues behind the ones on screen, so none blink out", async () => {
    open(session({ delivery: hls() }));
    renderAt(`/watch/${ID}`);
    const element = await video();
    const tracks = fakeTextTracks(element);
    const count = () => element.querySelectorAll("track").length;

    await userEvent.click(screen.getByRole("button", { name: "Subtitles and audio" }));
    const group = screen.getByRole("radiogroup", { name: "Subtitle track" });
    await userEvent.click(within(group).getByRole("radio", { name: /English/ }));

    // The chosen track is shown as soon as it is in the page, not left disabled.
    await waitFor(() => expect(count()).toBe(1));
    expect(slot(element, 0).id).toBe("embedded-0#0");
    await waitFor(() => expect(tracks.mode("embedded-0#0")).toBe("showing"));

    // Conversion has written cues only to 00:05, so a fresher copy is worth asking for.
    tracks.setCues("embedded-0#0", [{ startTime: 0, endTime: 5, line: "auto" }]);
    fireEvent.load(slot(element, 0));

    await waitFor(() => expect(count()).toBe(2), { timeout: 4000 });
    expect(slot(element, 1).id).toBe("embedded-0#1");
    expect(slot(element, 1).getAttribute("src")).not.toBe(slot(element, 0).getAttribute("src"));

    // It loads hidden, so the cues already on screen keep playing while it arrives.
    expect(tracks.mode("embedded-0#0")).toBe("showing");
    expect(tracks.mode("embedded-0#1")).toBe("hidden");

    tracks.setCues("embedded-0#1", [
      { startTime: 0, endTime: 5, line: "auto" },
      { startTime: 6, endTime: 9, line: "auto" },
    ]);
    fireEvent.load(slot(element, 1));
    await waitFor(() => expect(tracks.mode("embedded-0#1")).toBe("showing"));
    expect(tracks.mode("embedded-0#0")).toBe("hidden");
  });
});

const nextUp = (overrides: Partial<NextEpisode> = {}): NextEpisode => ({
  episode_id: "e2",
  label: "S1 E2",
  title: "The Second",
  still_url: null,
  available: true,
  source_id: "s",
  source_name: "Season pack",
  file_index: 3,
  ...overrides,
});

describe("Next episode", () => {
  function episode(routes: Record<string, unknown>) {
    return open(session({ episode_id: "e1" }), {
      [`GET ${BASE}/tracks`]: { body: tracks({ direct_play: null, subtitles: [] }) },
      ...routes,
    });
  }

  async function nearTheEnd(element: HTMLVideoElement) {
    await waitFor(() => expect(element.getAttribute("src")).toContain("/stream"));
    Object.defineProperty(element, "duration", { configurable: true, value: 600 });
    Object.defineProperty(element, "currentTime", {
      configurable: true,
      value: 590,
      writable: true,
    });
    fireEvent(element, new Event("durationchange"));
    fireEvent(element, new Event("timeupdate"));
  }

  it("appears near the end, stops this session, and starts the next one", async () => {
    const calls = episode({
      [`GET ${BASE}/next-episode`]: { body: nextUp() },
      "POST /playback/sessions": { status: 201, body: session({ id: NEXT, token: "t2" }) },
      [`GET /playback/sessions/${NEXT}`]: { body: session({ id: NEXT, token: "t2" }) },
      [`GET /playback/sessions/${NEXT}/tracks`]: { body: tracks() },
    });
    renderAt(`/watch/${ID}`);
    const element = await video();
    expect(screen.queryByLabelText("Next episode")).toBeNull();
    await nearTheEnd(element);
    const card = await screen.findByLabelText("Next episode");
    expect(card).toHaveTextContent("S1 E2 · The Second");
    await userEvent.click(within(card).getByRole("button", { name: /Play next/ }));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /playback/sessions")).toBe(true));
    const order = calls.map((c) => c.key);
    expect(order.indexOf(`DELETE ${BASE}`)).toBeLessThan(order.indexOf("POST /playback/sessions"));
    expect(calls.find((c) => c.key === "POST /playback/sessions")?.body).toEqual({
      source_id: "s",
      file_index: 3,
    });
    expect(await screen.findByText("Playing S1 E2.")).toBeVisible();
  });

  it("counts down after the episode ends, and Cancel stops it", async () => {
    const calls = episode({
      [`GET ${BASE}/next-episode`]: { body: nextUp() },
      "GET /settings": { body: { next_episode_countdown_seconds: 5 } },
    });
    renderAt(`/watch/${ID}`);
    const element = await video();
    await nearTheEnd(element);
    fireEvent(element, new Event("ended"));
    expect(await screen.findByRole("timer")).toHaveTextContent("Starting in 5s");
    await userEvent.click(screen.getByRole("button", { name: "Cancel next episode" }));
    expect(screen.queryByLabelText("Next episode")).toBeNull();
    expect(calls.some((c) => c.key === "POST /playback/sessions")).toBe(false);
  });

  it("names a next episode that has no source, without a Play button", async () => {
    episode({
      [`GET ${BASE}/next-episode`]: {
        body: nextUp({ available: false, source_id: null, file_index: null }),
      },
    });
    renderAt(`/watch/${ID}`);
    await nearTheEnd(await video());
    const card = await screen.findByLabelText("Next episode");
    expect(card).toHaveTextContent("No source has this episode yet");
    expect(within(card).queryByRole("button", { name: /Play next/ })).toBeNull();
  });
});

const seriesSource = (): Source =>
  ({
    id: "55555555-5555-4555-8555-555555555555",
    media_id: MEDIA,
    media_title: "Cosmos",
    provider_id: "user",
    provider_name: "You",
    kind: "torrent_file",
    display_name: "Cosmos pack",
    info_hash: "a".repeat(40),
    authorization_state: "user_supplied",
    rights_confirmation_at: "2026-11-02T12:00:00",
    rights_statement: null,
    rights_url: null,
    availability_status: "ready",
    total_size_bytes: 1,
    last_checked_at: null,
    last_error: null,
    health: {
      active: false,
      downloading: false,
      download_progress: null,
      last_status: null,
      last_played_at: null,
      download_rate: null,
      peers: null,
      message: null,
    },
    files: [
      {
        index: 0,
        path: "Cosmos.S01E02.mkv",
        size_bytes: 1,
        media_kind: "video",
        is_selected: false,
        episode_id: "e2",
        season: 1,
        episode: 2,
        content_type: "video/x-matroska",
        playability: "browser_dependent",
      },
    ],
    created_at: "2020-01-01T00:00:00Z",
  }) as unknown as Source;

describe("Series", () => {
  it("offers the episode up next on the title page", async () => {
    const detail = {
      ...card({ media_type: "series", title: "Cosmos" }),
      original_title: null,
      release_date: null,
      runtime_seconds: null,
      languages: [],
      credits: [],
      age_rating: null,
      rating: null,
      seasons: [],
      up_next: {
        episode_id: "e2",
        season_number: 1,
        episode_number: 2,
        label: "S1 E2",
        title: "One Voice",
        resume: true,
        position_seconds: 600,
      },
      metadata: { provider: "tmdb", external_id: "tv/1", confidence: 1, attribution: null },
    } as MediaDetail;
    stubApi({
      [`GET /media/${MEDIA}`]: { body: detail },
      "GET /sources": {
        body: { items: [seriesSource()], total: 1, page: 1, page_size: 100 },
      },
    });
    renderAt(`/title/${MEDIA}`);
    expect(await screen.findByRole("button", { name: "Resume S1 E2: One Voice" })).toBeVisible();
  });

  it("labels Continue Watching cards with their episode", async () => {
    stubApi({
      "GET /catalog/home": {
        body: {
          featured: null,
          library_size: 1,
          rails: [
            {
              kind: "media",
              id: "continue-watching",
              title: "Continue Watching",
              items: [
                card({
                  media_type: "series",
                  title: "Cosmos",
                  episode_id: "e3",
                  episode_label: "S1 E3",
                  episode_title: "Harmony",
                  is_up_next: true,
                }),
              ],
            },
          ],
        },
      },
    });
    renderAt("/");
    expect(await screen.findByText("Up next: S1 E3 · Harmony")).toBeVisible();
  });
});
