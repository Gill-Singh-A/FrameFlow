import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { MediaDetail, PlaybackSession, Source } from "../src/api/types";
import { clock, movieTarget, rate } from "../src/features/player/playback";
import { card, renderAt, stubApi } from "./helpers";

const ID = "44444444-4444-4444-8444-444444444444";
const MEDIA = card().id;

const session = (overrides: Partial<PlaybackSession> = {}): PlaybackSession => ({
  id: ID,
  token: "tok",
  stream_url: `/api/v1/playback/sessions/${ID}/stream?token=tok`,
  media_id: MEDIA,
  episode_id: null,
  source_id: "s",
  source_name: "Open Film",
  file_name: "film.mp4",
  media_title: "Open Film",
  content_type: "video/mp4",
  playability: "direct",
  status: "buffering",
  message: null,
  size_bytes: 1_000_000,
  duration_seconds: 60,
  resume_position_seconds: null,
  buffer: {
    buffered_bytes: 0,
    buffered_seconds: 0,
    startup_bytes: 100,
    startup_progress: 0.4,
    downloaded_spans: [
      [0, 0.12],
      [0.4, 0.55],
    ],
  },
  network: { peers: 3, seeds: 1, download_rate: 2_500_000, upload_rate: 0, downloaded_bytes: 0 },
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

const source = (overrides: Partial<Source> = {}): Source => ({
  id: "55555555-5555-4555-8555-555555555555",
  media_id: MEDIA,
  media_title: "Sherlock Jr.",
  provider_id: "user",
  provider_name: "You",
  kind: "torrent_file",
  display_name: "Open Film",
  info_hash: "a".repeat(40),
  authorization_state: "user_supplied",
  rights_confirmation_at: "2026-11-02T12:00:00",
  rights_statement: null,
  rights_url: null,
  availability_status: "ready",
  status_message: null,
  total_size_bytes: 1000,
  file_count: 1,
  hidden_file_count: 0,
  metadata_match_confidence: 1,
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
      path: "Pack/film.mp4",
      size_bytes: 1000,
      media_kind: "video",
      season: null,
      episode: null,
      episode_id: null,
      is_selected: false,
      content_type: "video/mp4",
      playability: "direct",
    },
  ],
  created_at: "2020-01-01T00:00:00Z",
  ...overrides,
});

const detail = (): MediaDetail => ({
  ...card(),
  original_title: null,
  release_date: null,
  runtime_seconds: 60,
  languages: [],
  credits: [],
  age_rating: null,
  rating: null,
  seasons: [],
  up_next: null,
  metadata: { provider: "tmdb", external_id: "movie/1", confidence: 1, attribution: null },
});

const sourcesPage = (...items: Source[]) => ({
  body: { items, total: items.length, page: 1, page_size: 100 },
});

describe("helpers", () => {
  it("formats clock times and rates", () => {
    expect(clock(0)).toBe("0:00");
    expect(clock(65)).toBe("1:05");
    expect(clock(3725)).toBe("1:02:05");
    expect(clock(Number.NaN)).toBe("0:00");
    expect(rate(512)).toBe("512 B/s");
    expect(rate(2_500_000)).toBe("2.4 MB/s");
  });

  it("never picks an unusable source", () => {
    expect(movieTarget([source({ authorization_state: "unverified" })])).toBeNull();
    expect(movieTarget([source({ availability_status: "pending_metadata" })])).toBeNull();
    expect(movieTarget([source()])?.file.index).toBe(0);
  });
});

describe("Play on the title page", () => {
  it("is absent without a source", async () => {
    stubApi({ [`GET /media/${MEDIA}`]: { body: detail() }, "GET /sources": sourcesPage() });
    renderAt(`/title/${MEDIA}`);
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("button", { name: /^play/i })).not.toBeInTheDocument();
  });

  it("offers Play for a format that needs conversion, and says so", async () => {
    const avi = source();
    avi.files = avi.files.map((f) => ({ ...f, playability: "needs_transcode", path: "film.avi" }));
    stubApi({ [`GET /media/${MEDIA}`]: { body: detail() }, "GET /sources": sourcesPage(avi) });
    renderAt(`/title/${MEDIA}`);
    expect(await screen.findByText(/converts it while you watch/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Play Sherlock Jr." })).toBeVisible();
  });

  it("starts a session and opens the player", async () => {
    const calls = stubApi({
      [`GET /media/${MEDIA}`]: { body: detail() },
      "GET /sources": sourcesPage(source()),
      "POST /playback/sessions": { status: 201, body: session() },
      [`GET /playback/sessions/${ID}`]: { body: session() },
    });
    renderAt(`/title/${MEDIA}`);
    await userEvent.click(await screen.findByRole("button", { name: "Play Sherlock Jr." }));
    expect(await screen.findByText(/Getting the video ready… 40%/)).toBeVisible();
    expect(screen.getByText(/3 peers · 2.4 MB\/s/)).toBeVisible();
    expect(calls.find((c) => c.key === "POST /playback/sessions")?.body).toEqual({
      source_id: source().id,
      file_index: 0,
    });
  });

  it("offers Resume when progress exists", async () => {
    stubApi({
      [`GET /media/${MEDIA}`]: {
        body: {
          ...detail(),
          progress: { fraction: 0.5, position_seconds: 30, duration_seconds: 60 },
        },
      },
      "GET /sources": sourcesPage(source()),
    });
    renderAt(`/title/${MEDIA}`);
    expect(await screen.findByRole("button", { name: "Resume Sherlock Jr." })).toBeVisible();
  });

  it("shows why a session could not start", async () => {
    stubApi({
      [`GET /media/${MEDIA}`]: { body: detail() },
      "GET /sources": sourcesPage(source()),
      "POST /playback/sessions": {
        status: 409,
        body: {
          error: { code: "playback_sessions_full", message: "Too many videos are playing." },
        },
      },
    });
    renderAt(`/title/${MEDIA}`);
    await userEvent.click(await screen.findByRole("button", { name: "Play Sherlock Jr." }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Too many videos");
  });
});

function openPlayer(body: PlaybackSession, extra: Record<string, unknown> = {}) {
  sessionStorage.setItem(`frameflow.playback.${ID}`, "tok");
  return stubApi({ [`GET /playback/sessions/${ID}`]: { body }, ...extra });
}

describe("Player", () => {
  it("explains a missing session", () => {
    sessionStorage.clear();
    renderAt(`/watch/${ID}`);
    expect(screen.getByText("This playback session has ended")).toBeVisible();
  });

  it("attaches the stream only once ready, and resumes the saved position", async () => {
    openPlayer(session({ status: "ready", resume_position_seconds: 42 }));
    renderAt(`/watch/${ID}`);
    const video = (await screen.findByLabelText("Open Film")) as HTMLVideoElement;
    await waitFor(() => expect(video.getAttribute("src")).toContain("/stream?token=tok"));
    expect(video.currentTime).toBe(42);
  });

  it("keeps the stream detached while buffering", async () => {
    openPlayer(session());
    renderAt(`/watch/${ID}`);
    await screen.findByText(/Getting the video ready/);
    const video = (await screen.findByLabelText("Open Film")) as HTMLVideoElement;
    expect(video.getAttribute("src")).toBeNull();
    expect(screen.getByRole("button", { name: "Play" })).toBeDisabled();
  });

  it("explains a swarm that never delivers", async () => {
    openPlayer(
      session({ status: "unavailable", message: "No peers or web seeds are sharing this file." }),
    );
    renderAt(`/watch/${ID}`);
    expect(await screen.findByRole("alert")).toHaveTextContent("No peers or web seeds");
  });

  it("supports keyboard control", async () => {
    openPlayer(session({ status: "ready" }));
    renderAt(`/watch/${ID}`);
    const video = (await screen.findByLabelText("Open Film")) as HTMLVideoElement;
    await waitFor(() => expect(video.getAttribute("src")).toBeTruthy());
    await waitFor(() => expect(screen.getByRole("button", { name: "Pause" })).toBeVisible());

    fireEvent.keyDown(window, { key: " " });
    expect(screen.getByRole("button", { name: "Play" })).toBeVisible();
    fireEvent.keyDown(window, { key: "k" });
    expect(screen.getByRole("button", { name: "Pause" })).toBeVisible();

    fireEvent.keyDown(window, { key: "m" });
    expect(screen.getByRole("button", { name: "Unmute" })).toBeVisible();
    fireEvent.keyDown(window, { key: "ArrowDown" });
    expect((screen.getByRole("slider", { name: "Volume" }) as HTMLInputElement).value).toBe("0");
  });

  it("steps back and forward ten seconds from the control bar", async () => {
    openPlayer(session({ status: "ready" }));
    renderAt(`/watch/${ID}`);
    const video = (await screen.findByLabelText("Open Film")) as HTMLVideoElement;
    await waitFor(() => expect(video.getAttribute("src")).toBeTruthy());
    Object.defineProperty(video, "duration", { value: 600, configurable: true });
    video.currentTime = 100;

    await userEvent.click(screen.getByRole("button", { name: "Forward 10 seconds" }));
    expect(video.currentTime).toBe(110);
    await userEvent.click(screen.getByRole("button", { name: "Back 10 seconds" }));
    expect(video.currentTime).toBe(100);

    // Neither step may leave the file: the start and the end both clamp.
    video.currentTime = 4;
    await userEvent.click(screen.getByRole("button", { name: "Back 10 seconds" }));
    expect(video.currentTime).toBe(0);
    video.currentTime = 595;
    await userEvent.click(screen.getByRole("button", { name: "Forward 10 seconds" }));
    expect(video.currentTime).toBe(600);
  });

  it("marks the downloaded parts of the file on the seek bar", async () => {
    openPlayer(session({ status: "ready" }));
    renderAt(`/watch/${ID}`);
    await screen.findByLabelText("Open Film");
    // The fixture reports two runs, as a file filled in priority tiers really is.
    const spans = await waitFor(() => {
      const found = screen.getAllByTestId("downloaded-span");
      expect(found).toHaveLength(2);
      return found;
    });
    expect(spans[0]).toHaveStyle({ left: "0.000%", width: "12.000%" });
    expect(spans[1]).toHaveStyle({ left: "40.000%", width: "15.000%" });
  });

  it("shows a buffering indicator when the stream waits", async () => {
    openPlayer(session({ status: "ready" }));
    renderAt(`/watch/${ID}`);
    const video = (await screen.findByLabelText("Open Film")) as HTMLVideoElement;
    await waitFor(() => expect(video.getAttribute("src")).toBeTruthy());
    fireEvent(video, new Event("waiting"));
    expect(await screen.findByText("Buffering")).toBeVisible();
    fireEvent(video, new Event("playing"));
    await waitFor(() => expect(screen.queryByText("Buffering")).not.toBeInTheDocument());
  });

  it("reconnects after a network error, from the last position", async () => {
    openPlayer(session({ status: "ready" }));
    renderAt(`/watch/${ID}`);
    const video = (await screen.findByLabelText("Open Film")) as HTMLVideoElement;
    await waitFor(() => expect(video.getAttribute("src")).toBeTruthy());
    video.currentTime = 33;
    fireEvent(video, new Event("timeupdate"));
    Object.defineProperty(video, "error", { configurable: true, value: { code: 2 } });
    video.currentTime = 0;
    fireEvent(video, new Event("error"));
    expect(await screen.findByText("Reconnecting")).toBeVisible();
    expect(video.currentTime).toBe(33);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("gives up after repeated network errors and says so", async () => {
    openPlayer(session({ status: "ready" }));
    renderAt(`/watch/${ID}`);
    const video = (await screen.findByLabelText("Open Film")) as HTMLVideoElement;
    await waitFor(() => expect(video.getAttribute("src")).toBeTruthy());
    Object.defineProperty(video, "error", { configurable: true, value: { code: 2 } });
    for (let attempt = 0; attempt < 4; attempt += 1) fireEvent(video, new Event("error"));
    expect(await screen.findByRole("alert")).toHaveTextContent("stream failed");
  });

  it("switches to conversion when the browser rejects the codec", async () => {
    const converted = session({
      status: "ready",
      delivery: { ...session().delivery, mode: "hls", state: "preparing", generation: 1 },
    });
    const calls = openPlayer(session({ status: "ready" }), {
      [`POST /playback/sessions/${ID}/delivery`]: { body: converted },
    });
    renderAt(`/watch/${ID}`);
    const video = (await screen.findByLabelText("Open Film")) as HTMLVideoElement;
    await waitFor(() => expect(video.getAttribute("src")).toContain("/stream"));
    Object.defineProperty(video, "error", {
      value: { code: 4 }, // MEDIA_ERR_SRC_NOT_SUPPORTED
    });
    fireEvent(video, new Event("error"));
    expect(await screen.findByText(/so FrameFlow is converting it/)).toBeVisible();
    expect(calls.find((c) => c.key === `POST /playback/sessions/${ID}/delivery`)?.body).toEqual({
      mode: "hls",
    });
  });

  it("keeps statistics off until asked, and Escape hides them", async () => {
    openPlayer(session({ status: "ready" }));
    renderAt(`/watch/${ID}`);
    await screen.findByLabelText("Open Film");
    expect(screen.queryByLabelText("Playback statistics", { selector: "dl" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Playback statistics" }));
    const panel = screen.getByLabelText("Playback statistics", { selector: "dl" });
    expect(within(panel).getByText("3 (1 seeds)")).toBeVisible();
    expect(within(panel).getByText("Direct play")).toBeVisible();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByLabelText("Playback statistics", { selector: "dl" })).toBeNull();
  });

  it("deletes downloaded data only after confirmation", async () => {
    const calls = openPlayer(session({ status: "ready" }), {
      [`POST /playback/sessions/${ID}/progress`]: { body: { is_watched: false } },
      [`DELETE /playback/sessions/${ID}`]: { status: 204 },
      [`GET /media/${MEDIA}`]: { body: detail() },
      "GET /sources": sourcesPage(),
    });
    renderAt(`/watch/${ID}`);
    await screen.findByLabelText("Open Film");
    await userEvent.click(screen.getByRole("button", { name: "Stop and delete downloaded data" }));
    const dialog = await screen.findByRole("dialog");
    expect(calls.some((c) => c.key.startsWith("DELETE"))).toBe(false);
    await userEvent.click(within(dialog).getByRole("button", { name: "Stop and delete" }));
    await waitFor(() =>
      expect(calls.find((c) => c.key.startsWith("DELETE"))?.url).toBe("?delete_data=true"),
    );
  });

  it("Back keeps the data and saves progress", async () => {
    const calls = openPlayer(session({ status: "ready" }), {
      [`POST /playback/sessions/${ID}/progress`]: { body: { is_watched: false } },
      [`DELETE /playback/sessions/${ID}`]: { status: 204 },
      [`GET /media/${MEDIA}`]: { body: detail() },
      "GET /sources": sourcesPage(),
    });
    renderAt(`/watch/${ID}`);
    const video = (await screen.findByLabelText("Open Film")) as HTMLVideoElement;
    await waitFor(() => expect(video.getAttribute("src")).toBeTruthy());
    await userEvent.click(screen.getByRole("button", { name: "Back" }));
    await waitFor(() => expect(calls.some((c) => c.key.startsWith("DELETE"))).toBe(true));
    expect(calls.find((c) => c.key.startsWith("DELETE"))?.url).toBe("");
    expect(calls.some((c) => c.key.endsWith("/progress"))).toBe(true);
    expect(calls.filter((c) => c.key.startsWith("DELETE"))).toHaveLength(1);
  });
});
