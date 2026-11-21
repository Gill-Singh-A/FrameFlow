import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Home, MediaDetail, Rail, SearchResponse } from "../src/api/types";
import { card, renderAt, stubApi } from "./helpers";

const rail = (id: string, title: string, items = [card()]): Rail => ({
  kind: "media",
  id,
  title,
  items,
});

function home(overrides: Partial<Home> = {}): Home {
  return { featured: card(), rails: [rail("movies", "Movies")], library_size: 1, ...overrides };
}

function detail(overrides: Partial<MediaDetail> = {}): MediaDetail {
  return {
    ...card(),
    original_title: null,
    release_date: "1924-04-21",
    runtime_seconds: 2700,
    languages: ["en"],
    credits: [
      { name: "Buster Keaton", role: "cast", job: null, character: "Projectionist" },
      { name: "Clyde Bruckman", role: "crew", job: "Writer", character: null },
    ],
    age_rating: null,
    rating: {
      value: 8.2,
      scale: 10,
      source: "TMDB user score",
      retrieved_at: "2026-01-01T00:00:00Z",
    },
    seasons: [],
    up_next: null,
    metadata: {
      provider: "tmdb",
      external_id: "movie/1",
      confidence: 1,
      attribution: "This product uses the TMDB API but is not endorsed or certified by TMDB.",
    },
    ...overrides,
  };
}

const searchResponse = (overrides: Partial<SearchResponse> = {}): SearchResponse => ({
  query: "x",
  library: [],
  discovered: [],
  providers: [
    { provider: "tmdb", display_name: "TMDB", status: "ok", message: null },
    { provider: "tvmaze", display_name: "TVmaze", status: "ok", message: null },
  ],
  ...overrides,
});

const result = {
  provider: "tvmaze",
  provider_name: "TVmaze",
  external_id: "82",
  media_type: "series" as const,
  is_documentary: false,
  title: "Planet Earth",
  year: 2006,
  overview: "Nature.",
  language: "en",
  genres: ["Nature"],
  poster_url: null,
  media_id: null,
};

describe("Home", () => {
  it("shows a skeleton while loading", () => {
    stubApi({ "GET /catalog/home": () => new Promise<never>(() => undefined) });
    renderAt("/");
    expect(screen.getByTestId("home-skeleton")).toBeInTheDocument();
  });

  it("guides a new user from the empty state", async () => {
    stubApi({
      "GET /catalog/home": { body: home({ featured: null, rails: [], library_size: 0 }) },
    });
    renderAt("/");
    expect(await screen.findByText("Your library is empty")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /find something to add/i })).toHaveAttribute(
      "href",
      "/search",
    );
  });

  it("shows only rails the server returned, and no Play control", async () => {
    stubApi({ "GET /catalog/home": { body: home() } });
    renderAt("/");
    const hero = await screen.findByRole("region", { name: "Featured" });
    expect(within(hero).getByRole("link", { name: /more info/i })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Movies" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Continue Watching" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /play/i })).not.toBeInTheDocument();
  });

  it("shows progress on a partly watched card", async () => {
    const item = card({
      progress: { fraction: 0.4, position_seconds: 40, duration_seconds: 100 },
    });
    stubApi({
      "GET /catalog/home": {
        body: home({ rails: [rail("continue-watching", "Continue Watching", [item])] }),
      },
    });
    renderAt("/");
    expect(await screen.findByRole("progressbar")).toHaveAttribute("aria-valuenow", "40");
  });

  it("offers retry when the server fails", async () => {
    let attempts = 0;
    stubApi({
      get "GET /catalog/home"() {
        attempts += 1;
        return attempts === 1
          ? { status: 500, body: { error: { code: "internal_error", message: "Broken." } } }
          : { body: home() };
      },
    });
    renderAt("/");
    expect(await screen.findByRole("alert")).toHaveTextContent("Broken.");
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("region", { name: "Featured" })).toBeInTheDocument();
  });

  it("toggles My List from a card", async () => {
    const calls = stubApi({
      "GET /catalog/home": { body: home() },
      [`POST /media/${card().id}/my-list`]: { body: { in_my_list: true } },
    });
    renderAt("/");
    const rails = await screen.findByRole("region", { name: "Movies" });
    await userEvent.click(within(rails).getByRole("button", { name: /add sherlock jr/i }));
    await waitFor(() =>
      expect(calls.find((c) => c.key.startsWith("POST"))?.body).toEqual({ in_list: true }),
    );
  });
});

describe("Search", () => {
  it("debounces typing into one request", async () => {
    const calls = stubApi({ "GET /catalog/search": { body: searchResponse() } });
    renderAt("/search");
    await userEvent.type(screen.getByRole("searchbox"), "dune");
    await screen.findByText("No matches");
    expect(calls.filter((c) => c.key === "GET /catalog/search").map((c) => c.url)).toEqual([
      "?q=dune",
    ]);
  });

  it("separates library hits from catalog matches and never offers Play", async () => {
    stubApi({
      "GET /catalog/search": {
        body: searchResponse({ library: [card()], discovered: [result] }),
      },
    });
    renderAt("/search?q=x");
    const library = await screen.findByRole("region", { name: "In your library" });
    expect(within(library).getByText("Sherlock Jr.", { selector: "h3" })).toBeInTheDocument();
    const catalog = screen.getByRole("region", { name: "Catalog matches" });
    expect(within(catalog).getByText(/have no playable source/i)).toBeInTheDocument();
    expect(within(catalog).getByText("Details from TVmaze")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /play/i })).not.toBeInTheDocument();
  });

  it("adds a result then opens its title page", async () => {
    const id = "22222222-2222-4222-8222-222222222222";
    const calls = stubApi({
      "GET /catalog/search": { body: searchResponse({ discovered: [result] }) },
      "POST /media": { status: 201, body: { id, created: true } },
      [`GET /media/${id}`]: { body: detail({ id, title: "Planet Earth" }) },
      "GET /sources": { body: { items: [], total: 0, page: 1, page_size: 100 } },
    });
    renderAt("/search?q=x");
    await userEvent.click(await screen.findByRole("button", { name: /add to library/i }));
    expect(await screen.findByRole("heading", { level: 1, name: "Planet Earth" })).toBeVisible();
    expect(calls.find((c) => c.key === "POST /media")?.body).toEqual({
      provider: "tvmaze",
      external_id: "82",
    });
  });

  it("explains a failed add in place", async () => {
    stubApi({
      "GET /catalog/search": { body: searchResponse({ discovered: [result] }) },
      "POST /media": {
        status: 503,
        body: { error: { code: "provider_unavailable", message: "TVmaze is unavailable." } },
      },
    });
    renderAt("/search?q=x");
    await userEvent.click(await screen.findByRole("button", { name: /add to library/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent("TVmaze is unavailable.");
  });

  it("reports provider trouble without hiding results", async () => {
    stubApi({
      "GET /catalog/search": {
        body: searchResponse({
          library: [card()],
          providers: [
            { provider: "tmdb", display_name: "TMDB", status: "not_configured", message: null },
            {
              provider: "tvmaze",
              display_name: "TVmaze",
              status: "unavailable",
              message: "The provider could not be reached.",
            },
          ],
        }),
      },
    });
    renderAt("/search?q=x");
    expect(await screen.findByText(/TVmaze: The provider could not be reached/)).toBeVisible();
    expect(screen.getByText(/TMDB is not set up/)).toBeVisible();
    expect(screen.getByText("Sherlock Jr.", { selector: "h3" })).toBeVisible();
  });

  it("sends filters to the server", async () => {
    const calls = stubApi({ "GET /catalog/search": { body: searchResponse() } });
    renderAt("/search?q=x&type=series&year=2006&language=en&genre=Drama");
    await screen.findByText("No matches");
    expect(calls.at(-1)?.url).toBe("?q=x&type=series&genre=Drama&year=2006&language=en");
  });
});

describe("Detail", () => {
  const id = card().id;

  const noSources = { "GET /sources": { body: { items: [], total: 0, page: 1, page_size: 100 } } };

  it("shows labelled metadata and states that playback is unavailable", async () => {
    stubApi({ [`GET /media/${id}`]: { body: detail() }, ...noSources });
    renderAt(`/title/${id}`);
    expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent("Sherlock Jr.");
    expect(screen.getByText("TMDB user score")).toBeVisible();
    expect(screen.getByText("45m")).toBeVisible();
    expect(screen.getByText("Buster Keaton")).toBeVisible();
    expect(screen.getByText(/not endorsed or certified/)).toBeVisible();
    const sources = screen.getByRole("region", { name: "Sources" });
    await userEvent.click(within(sources).getByRole("button", { name: /Sources/ }));
    expect(await within(sources).findByText("Nothing to play yet.")).toBeVisible();
    expect(within(sources).getByText(/saves its description, not the video/)).toBeVisible();
    expect(screen.queryByRole("button", { name: /^play/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /play/i })).not.toBeInTheDocument();
  });

  it("finds the title in an open catalog and attaches what is added to it", async () => {
    const calls = stubApi({
      [`GET /media/${id}`]: { body: detail() },
      ...noSources,
      "GET /sources/providers": {
        body: [
          {
            id: "internet_archive",
            display_name: "Internet Archive",
            enabled: true,
            source_policy:
              "Only items that declare a Creative Commons license or public-domain mark.",
          },
        ],
      },
      "GET /sources/search": {
        body: {
          results: [
            {
              provider_id: "internet_archive",
              provider_name: "Internet Archive",
              source_id: "SherlockJr1924",
              title: "Sherlock Jr.",
              year: 1924,
              rights_statement: "Public Domain Mark",
              rights_url: null,
              size_bytes: null,
            },
          ],
          unavailable: [],
        },
      },
      "POST /sources/import/catalog": { status: 201, body: { id: "s1", created: true } },
    });
    renderAt(`/title/${id}`);
    const sources = await screen.findByRole("region", { name: "Sources" });
    await userEvent.click(within(sources).getByRole("button", { name: /Sources/ }));
    // The search starts with the title, so the right film is one click away.
    expect(await within(sources).findByLabelText("Search open catalogs")).toHaveValue(
      "Sherlock Jr.",
    );
    await userEvent.click(
      await within(sources).findByRole("button", { name: "Add source: Sherlock Jr." }),
    );
    await waitFor(() =>
      expect(calls.find((c) => c.key === "POST /sources/import/catalog")?.body).toEqual({
        provider_id: "internet_archive",
        source_id: "SherlockJr1924",
        media_id: id,
      }),
    );
    expect(calls.find((c) => c.key === "GET /sources/search")?.url).toContain("q=Sherlock+Jr.");
  });

  it("navigates seasons", async () => {
    const episode = (n: number, title: string) => ({
      id: `e${n}`,
      episode_number: n,
      title,
      overview: null,
      air_date: null,
      runtime_seconds: 3600,
      still_url: null,
      progress: null,
      is_watched: n === 1,
    });
    const season = (n: number, title: string) => ({
      id: `s${n}`,
      season_number: n,
      title: null,
      overview: null,
      air_date: null,
      poster_url: null,
      episodes: [episode(n, title)],
    });
    stubApi({
      [`GET /media/${id}`]: {
        body: detail({ media_type: "series", seasons: [season(1, "Pilot"), season(2, "Return")] }),
      },
      ...noSources,
    });
    renderAt(`/title/${id}`);
    expect((await screen.findAllByText("Pilot")).length).toBeGreaterThan(0);
    expect(screen.getByLabelText("Watched")).toBeVisible();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Season" }), "s2");
    expect(screen.getAllByText("Return").length).toBeGreaterThan(0);
    expect(screen.queryByText("Pilot")).not.toBeInTheDocument();
  });

  it("opens the first numbered season, lists specials last, and does not count them", async () => {
    const season = (n: number, title: string) => ({
      id: `s${n}`,
      season_number: n,
      title: null,
      overview: null,
      air_date: null,
      poster_url: null,
      episodes: [
        {
          id: `e${n}`,
          episode_number: 1,
          title,
          overview: null,
          air_date: null,
          runtime_seconds: null,
          still_url: null,
          progress: null,
          is_watched: false,
        },
      ],
    });
    stubApi({
      [`GET /media/${id}`]: {
        body: detail({
          media_type: "series",
          seasons: [season(0, "Bonus"), season(1, "Pilot"), season(2, "Return")],
        }),
      },
      ...noSources,
    });
    renderAt(`/title/${id}`);
    expect(await screen.findByRole("heading", { level: 3, name: "Pilot" })).toBeVisible();
    expect(screen.queryByRole("heading", { level: 3, name: "Bonus" })).not.toBeInTheDocument();
    const select = screen.getByRole("combobox", { name: "Season" });
    expect(
      within(select)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual(["Season 1", "Season 2", "Specials"]);
    expect(screen.getByText("2 seasons")).toBeVisible();
  });

  it("removes only after confirmation", async () => {
    const calls = stubApi({
      [`GET /media/${id}`]: { body: detail() },
      ...noSources,
      [`DELETE /media/${id}`]: { status: 204 },
      "GET /catalog/home": { body: home({ featured: null, rails: [], library_size: 0 }) },
    });
    renderAt(`/title/${id}`);
    await userEvent.click(await screen.findByRole("button", { name: "Remove" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("can't be undone");
    expect(calls.some((c) => c.key.startsWith("DELETE"))).toBe(false);
    await userEvent.click(within(dialog).getByRole("button", { name: "Remove from library" }));
    expect(await screen.findByText("Your library is empty")).toBeInTheDocument();
    expect(calls.some((c) => c.key.startsWith("DELETE"))).toBe(true);
  });

  it("corrects a match through the dialog", async () => {
    const calls = stubApi({
      [`GET /media/${id}`]: { body: detail() },
      ...noSources,
      [`GET /media/${id}/metadata/candidates`]: {
        body: {
          candidates: [
            { ...result, confidence: 0.91 },
            {
              ...result,
              provider: "tmdb",
              external_id: "movie/1",
              title: "Current",
              confidence: 0.8,
            },
          ],
          providers: [],
        },
      },
      [`POST /media/${id}/metadata/match`]: { body: detail({ title: "Planet Earth" }) },
    });
    renderAt(`/title/${id}`);
    await userEvent.click(await screen.findByRole("button", { name: "Fix match" }));
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("91% likely")).toBeVisible();
    expect(within(dialog).getByRole("button", { name: /current/i })).toBeDisabled();
    await userEvent.click(within(dialog).getByRole("button", { name: /use: planet earth/i }));
    await waitFor(() =>
      expect(calls.find((c) => c.key.endsWith("/match"))?.body).toEqual({
        provider: "tvmaze",
        external_id: "82",
        confidence: 1,
      }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("treats a missing title as a friendly state", async () => {
    stubApi({
      [`GET /media/${id}`]: {
        status: 404,
        body: { error: { code: "media_not_found", message: "No." } },
      },
    });
    renderAt(`/title/${id}`);
    expect(await screen.findByText("This title isn't in your library")).toBeVisible();
  });
});

describe("Browse, My List, Settings", () => {
  it("filters browse pages by route", async () => {
    const calls = stubApi({
      "GET /media": { body: { items: [card()], total: 1, page: 1, page_size: 100 } },
    });
    renderAt("/documentaries");
    expect(await screen.findByText("Sherlock Jr.", { selector: "h3" })).toBeVisible();
    expect(calls[0]?.url).toContain("type=documentary");
  });

  it("decodes genre routes", async () => {
    const calls = stubApi({
      "GET /media": { body: { items: [], total: 0, page: 1, page_size: 100 } },
    });
    renderAt("/genre/Science%20Fiction");
    expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent("Science Fiction");
    await screen.findByText("Nothing here yet");
    expect(calls[0]?.url).toContain("genre=Science+Fiction");
  });

  it("explains an empty My List", async () => {
    stubApi({ "GET /library/my-list": { body: [] } });
    renderAt("/my-list");
    expect(await screen.findByText("Your list is empty")).toBeVisible();
  });

  it("shows an unconfigured provider and honest unavailable features", async () => {
    const calls = stubApi({
      "GET /settings": {
        body: {
          featured_enabled: true,
          next_episode_countdown_seconds: 10,
          conversion: {
            enabled: true,
            ffmpeg_found: true,
            default_profile: "720p",
            max_profile: "1080p",
            max_sessions: 1,
          },
          torrent_engine: {
            version: "2.1.1.0",
            running: false,
            listening: false,
            listen_port: null,
            active_torrents: 0,
            max_active_sessions: 2,
            dht_enabled: true,
            pex_enabled: true,
          },
          torrent_search: {
            any_enabled: false,
            auto_source_enabled: false,
          },
          metadata_providers: [
            {
              id: "tmdb",
              display_name: "TMDB",
              configured: false,
              attribution: "TMDB attribution",
              media_types: ["movie"],
            },
          ],
        },
      },
      "PATCH /settings": {
        body: {
          featured_enabled: false,
          next_episode_countdown_seconds: 10,
          conversion: {
            enabled: true,
            ffmpeg_found: true,
            default_profile: "720p",
            max_profile: "1080p",
            max_sessions: 1,
          },
          torrent_search: {
            any_enabled: false,
            auto_source_enabled: false,
          },
          metadata_providers: [],
          torrent_engine: {
            version: "2.1.1.0",
            running: false,
            listening: false,
            listen_port: null,
            active_torrents: 0,
            max_active_sessions: 2,
            dht_enabled: true,
            pex_enabled: true,
          },
        },
      },
      "GET /health/ready": {
        body: {
          status: "ok",
          version: "0.1.0",
          checks: [{ name: "torrent_engine", status: "ok", detail: "libtorrent 2.1.1.0" }],
        },
      },
      "GET /catalog/home": { body: home() },
    });
    renderAt("/settings");
    expect(await screen.findByText("Not set up")).toBeVisible();
    expect(await screen.findByText("libtorrent 2.1.1.0")).toBeVisible();
    expect(screen.getByText(/Image-based subtitles/)).toBeVisible();
    expect(screen.getByText("On, 720p by default, 1 at a time")).toBeVisible();
    expect(screen.getByText(/No peer connections are open/)).toBeVisible();
    await userEvent.click(screen.getByRole("checkbox", { name: /featured title/i }));
    await waitFor(() =>
      expect(calls.find((c) => c.key === "PATCH /settings")?.body).toEqual({
        featured_enabled: false,
      }),
    );
    await userEvent.selectOptions(screen.getByLabelText("Next episode countdown"), "0");
    await waitFor(() =>
      expect(calls.filter((c) => c.key === "PATCH /settings").at(-1)?.body).toEqual({
        next_episode_countdown_seconds: 0,
      }),
    );
  });

  it("removes a title from a library card after confirming", async () => {
    const calls = stubApi({
      "GET /media": { body: { items: [card()], total: 1, page: 1, page_size: 60 } },
      [`DELETE /media/${card().id}`]: { status: 204 },
    });
    renderAt("/movies");
    await userEvent.click(
      await screen.findByRole("button", { name: "Remove Sherlock Jr. from library" }),
    );
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("Its sources and any downloaded media stay");
    await userEvent.click(within(dialog).getByRole("button", { name: "Keep" }));
    expect(calls.some((c) => c.key.startsWith("DELETE"))).toBe(false);

    await userEvent.click(screen.getByRole("button", { name: "Remove Sherlock Jr. from library" }));
    await userEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", { name: "Remove from library" }),
    );
    await waitFor(() =>
      expect(calls.some((c) => c.key === `DELETE /media/${card().id}`)).toBe(true),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("shows a not-found page", () => {
    renderAt("/nope");
    expect(screen.getByText("This page doesn't exist")).toBeVisible();
  });
});
