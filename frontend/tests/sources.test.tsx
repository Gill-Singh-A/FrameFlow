import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Source, SourceFile } from "../src/api/types";
import { bytes, rightsLabel } from "../src/features/sources/SourceCard";
import { renderAt, stubApi } from "./helpers";

const file = (overrides: Partial<SourceFile> = {}): SourceFile => ({
  index: 0,
  path: "Pack/film.mkv",
  size_bytes: 2_000_000_000,
  media_kind: "video",
  season: null,
  episode: null,
  episode_id: null,
  is_selected: false,
  content_type: "video/x-matroska",
  playability: "browser_dependent",
  ...overrides,
});

const source = (overrides: Partial<Source> = {}): Source => ({
  id: "33333333-3333-4333-8333-333333333333",
  media_id: null,
  media_title: null,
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
  total_size_bytes: 2_000_000_000,
  file_count: 3,
  hidden_file_count: 1,
  metadata_match_confidence: null,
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
    file(),
    file({ index: 1, path: "Pack/extra.mkv", size_bytes: 1000 }),
    file({ index: 2, path: "Pack/subs.srt", size_bytes: 500, media_kind: "subtitle" }),
  ],
  created_at: "2020-01-01T00:00:00Z",
  ...overrides,
});

async function openImport() {
  const [button] = await screen.findAllByRole("button", { name: /add source/i });
  await userEvent.click(button as HTMLElement);
}

const page = (...items: Source[]) => ({
  body: { items, total: items.length, page: 1, page_size: 100 },
});
const catalogsOff = {
  "GET /sources/providers": {
    body: [
      {
        id: "internet_archive",
        display_name: "Internet Archive",
        enabled: false,
        source_policy: null,
      },
    ],
  },
};

describe("source helpers", () => {
  it("formats sizes", () => {
    expect(bytes(null)).toBeNull();
    expect(bytes(500)).toBe("500 B");
    expect(bytes(1536)).toBe("1.5 KB");
    expect(bytes(5 * 1024 ** 3)).toBe("5.0 GB");
  });

  it.each([
    [source({ authorization_state: "unverified" }), /Rights are unknown/],
    [source({ authorization_state: "disabled" }), /turned off/],
    [
      source({
        authorization_state: "authorized_catalog",
        provider_name: "Internet Archive",
        rights_statement: "Public Domain Mark",
      }),
      /Internet Archive declares: Public Domain Mark/,
    ],
    [source(), /You confirmed access/],
  ])("reports rights without claiming legality", (item, expected) => {
    const label = rightsLabel(item);
    expect(label).toMatch(expected);
    expect(label).not.toMatch(/legal|verified/i);
  });
});

describe("Sources page", () => {
  it("shows an empty state and how to enable catalogs", async () => {
    stubApi({ "GET /sources": page(), ...catalogsOff });
    renderAt("/sources");
    expect(await screen.findByText("No sources yet")).toBeVisible();
    expect(await screen.findByText("CATALOG_INTERNET_ARCHIVE_ENABLED=true")).toBeVisible();
  });

  it("will not import until rights are confirmed", async () => {
    const calls = stubApi({
      "GET /sources": page(),
      ...catalogsOff,
      "POST /sources/import/magnet": { status: 201, body: { id: "x", created: true } },
    });
    renderAt("/sources");
    await openImport();
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Magnet link" }));
    await userEvent.type(within(dialog).getByRole("textbox"), "magnet:?xt=urn:btih:abc");

    const submit = within(dialog).getByRole("button", { name: "Add source" });
    expect(submit).toBeDisabled();
    await userEvent.click(within(dialog).getByRole("checkbox"));
    expect(submit).toBeEnabled();
    await userEvent.click(submit);
    await waitFor(() =>
      expect(calls.find((c) => c.key === "POST /sources/import/magnet")?.body).toEqual({
        magnet_uri: "magnet:?xt=urn:btih:abc",
        rights_confirmed: true,
      }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("uploads a .torrent as raw bytes without a JSON content type", async () => {
    let contentType: string | null = "unset";
    let url = "";
    const original = stubApi({
      "GET /sources": page(),
      ...catalogsOff,
      "POST /sources/import/torrent": { status: 201, body: { id: "x", created: true } },
    });
    const mock = globalThis.fetch as unknown as (u: string, i?: RequestInit) => Promise<Response>;
    globalThis.fetch = ((input: string, init?: RequestInit) => {
      if (init?.method === "POST") {
        contentType = new Headers(init.headers).get("content-type");
        url = input;
      }
      return mock(input, init);
    }) as typeof fetch;
    renderAt("/sources");
    await openImport();
    const dialog = await screen.findByRole("dialog");
    await userEvent.upload(
      within(dialog).getByLabelText(/choose a .torrent file/i),
      new File(["d4:infodee"], "a.torrent"),
    );
    await userEvent.click(within(dialog).getByRole("checkbox"));
    await userEvent.click(within(dialog).getByRole("button", { name: "Add source" }));
    await waitFor(() => expect(url).toContain("rights_confirmed=true"));
    expect(contentType).toBeNull();
    expect(original.length).toBeGreaterThan(0);
  });

  it("shows why an import was refused, inside the dialog", async () => {
    stubApi({
      "GET /sources": page(),
      ...catalogsOff,
      "POST /sources/import/magnet": {
        status: 422,
        body: { error: { code: "invalid_magnet", message: "This is not a valid magnet." } },
      },
    });
    renderAt("/sources");
    await openImport();
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Magnet link" }));
    await userEvent.type(within(dialog).getByRole("textbox"), "x");
    await userEvent.click(within(dialog).getByRole("checkbox"));
    await userEvent.click(within(dialog).getByRole("button", { name: "Add source" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("not a valid magnet");
  });

  it("preselects the largest video, and saving sends only chosen files", async () => {
    const item = source();
    const calls = stubApi({
      "GET /sources": page(item),
      ...catalogsOff,
      [`POST /sources/${item.id}/select-files`]: { body: item },
    });
    renderAt("/sources");
    const boxes = await screen.findAllByRole("checkbox");
    expect(boxes[0]).toBeChecked();
    expect(boxes[1]).not.toBeChecked();
    await userEvent.click(boxes[2] as HTMLElement);
    await userEvent.click(screen.getByRole("button", { name: "Save selection" }));
    await waitFor(() =>
      expect(calls.find((c) => c.key.endsWith("/select-files"))?.body).toEqual({
        file_indices: [0, 2],
      }),
    );
    expect(screen.getByText("1 non-media hidden", { exact: false })).toBeVisible();
  });

  it("does not guess a selection for episode packs", async () => {
    const item = source({
      files: [file({ episode: 1, season: 1 }), file({ index: 1, episode: 2, season: 1 })],
    });
    stubApi({ "GET /sources": page(item), ...catalogsOff });
    renderAt("/sources");
    const boxes = await screen.findAllByRole("checkbox");
    expect(boxes.every((box) => !(box as HTMLInputElement).checked)).toBe(true);
    expect(screen.getByText("S01E02")).toBeVisible();
  });

  it("offers Inspect for a magnet and explains it", async () => {
    const item = source({
      kind: "magnet",
      availability_status: "pending_metadata",
      files: [],
      total_size_bytes: null,
      file_count: null,
    });
    const calls = stubApi({
      "GET /sources": page(item),
      ...catalogsOff,
      [`POST /sources/${item.id}/inspect`]: { status: 202, body: item },
    });
    renderAt("/sources");
    await userEvent.click(await screen.findByRole("button", { name: "Inspect" }));
    expect(screen.getByText(/downloads no media/)).toBeVisible();
    await waitFor(() => expect(calls.some((c) => c.key.endsWith("/inspect"))).toBe(true));
  });

  it("explains a timeout and offers a retry", async () => {
    stubApi({
      "GET /sources": page(
        source({
          kind: "magnet",
          availability_status: "metadata_timeout",
          status_message: "No peer provided this torrent's metadata in time.",
          files: [],
        }),
      ),
      ...catalogsOff,
    });
    renderAt("/sources");
    expect(await screen.findByText(/No peer provided/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Try again" })).toBeVisible();
  });

  it("hides file selection and inspection for unusable sources", async () => {
    stubApi({
      "GET /sources": page(source({ authorization_state: "unverified" })),
      ...catalogsOff,
    });
    renderAt("/sources");
    expect(await screen.findByText(/Rights are unknown/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Save selection" })).not.toBeInTheDocument();
  });

  it("keeps cached data unless the user opts in", async () => {
    const item = source();
    const calls = stubApi({
      "GET /sources": page(item),
      ...catalogsOff,
      [`DELETE /sources/${item.id}`]: { status: 204 },
    });
    renderAt("/sources");
    await userEvent.click(await screen.findByRole("button", { name: /remove source open film/i }));
    await userEvent.click(await screen.findByRole("button", { name: "Remove source" }));
    await waitFor(() => expect(calls.some((c) => c.key.startsWith("DELETE"))).toBe(true));
    expect(calls.find((c) => c.key.startsWith("DELETE"))?.url).toBe("");
  });

  it("deletes cached data only with the explicit checkbox", async () => {
    const item = source();
    const calls = stubApi({
      "GET /sources": page(item),
      ...catalogsOff,
      [`DELETE /sources/${item.id}`]: { status: 204 },
    });
    renderAt("/sources");
    await userEvent.click(await screen.findByRole("button", { name: /remove source open film/i }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("checkbox"));
    await userEvent.click(within(dialog).getByRole("button", { name: "Remove source" }));
    await waitFor(() =>
      expect(calls.find((c) => c.key.startsWith("DELETE"))?.url).toBe("?delete_data=true"),
    );
  });

  it("matches an unmatched source through candidates", async () => {
    const item = source();
    const calls = stubApi({
      "GET /sources": page(item),
      ...catalogsOff,
      [`GET /sources/${item.id}/metadata/candidates`]: {
        body: {
          candidates: [
            {
              provider: "tmdb",
              provider_name: "TMDB",
              external_id: "movie/1",
              media_type: "movie",
              is_documentary: false,
              title: "Open Film",
              year: 1929,
              overview: null,
              language: "en",
              genres: [],
              poster_url: null,
              media_id: null,
              confidence: 0.8,
            },
          ],
          providers: [],
        },
      },
      [`POST /sources/${item.id}/attach`]: { body: item },
    });
    renderAt("/sources");
    expect(await screen.findByText("Not matched to a title yet.")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Match to a title" }));
    await userEvent.click(await screen.findByRole("button", { name: "Use: Open Film" }));
    await waitFor(() =>
      expect(calls.find((c) => c.key.endsWith("/attach"))?.body).toEqual({
        provider: "tmdb",
        external_id: "movie/1",
      }),
    );
  });

  it("searches enabled catalogs and shows declared rights", async () => {
    const calls = stubApi({
      "GET /sources": page(),
      "GET /sources/providers": {
        body: [
          {
            id: "internet_archive",
            display_name: "Internet Archive",
            enabled: true,
            source_policy: "Declared licenses only.",
          },
        ],
      },
      "GET /sources/search": {
        body: {
          results: [
            {
              provider_id: "internet_archive",
              provider_name: "Internet Archive",
              source_id: "open_film",
              title: "Open Film",
              year: 1929,
              description: null,
              rights_statement: "Public Domain Mark",
              rights_url: null,
            },
          ],
          unavailable: [],
        },
      },
      "POST /sources/import/catalog": { status: 201, body: { id: "x", created: true } },
    });
    renderAt("/sources");
    await userEvent.type(await screen.findByRole("searchbox"), "open");
    expect(await screen.findByText("Internet Archive declares: Public Domain Mark")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Add source: Open Film" }));
    await waitFor(() =>
      expect(calls.find((c) => c.key === "POST /sources/import/catalog")?.body).toEqual({
        provider_id: "internet_archive",
        source_id: "open_film",
      }),
    );
  });
});
