import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { describe, expect, it } from "vitest";
import { PAIRING_REQUIRED } from "../src/api/client";
import type { AuthStatus, Diagnostics, NetworkResult } from "../src/api/types";
import { AuthGate } from "../src/features/auth/AuthGate";
import { BackupsSection } from "../src/features/settings/BackupsSection";
import { DevicesSection } from "../src/features/settings/DevicesSection";
import { DiagnosticsSection, verdictText } from "../src/features/settings/DiagnosticsSection";
import { StorageSection } from "../src/features/settings/StorageSection";
import { stubApi } from "./helpers";

function show(node: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

const status = (overrides: Partial<AuthStatus> = {}): AuthStatus => ({
  lan_enabled: true,
  trusted: false,
  local: false,
  device: null,
  ...overrides,
});

describe("Pairing", () => {
  it("shows the pairing screen to an unpaired LAN device, then the app", async () => {
    let paired = false;
    const calls = stubApi({
      "GET /auth/status": () =>
        new Response(JSON.stringify(status({ trusted: paired })), {
          headers: { "Content-Type": "application/json" },
        }),
      "POST /auth/pair": () => {
        paired = true;
        return new Response(JSON.stringify(status({ trusted: true })), {
          headers: { "Content-Type": "application/json" },
        });
      },
    });
    show(<AuthGate>Library</AuthGate>);
    expect(await screen.findByRole("heading", { name: "Pair this device" })).toBeVisible();
    expect(screen.queryByText("Library")).toBeNull();
    await userEvent.type(screen.getByLabelText("Pairing code"), "abcd-efgh");
    await userEvent.click(screen.getByRole("button", { name: "Pair" }));
    expect(await screen.findByText("Library")).toBeVisible();
    const body = calls.find((c) => c.key === "POST /auth/pair")?.body as {
      code: string;
      name: string;
    };
    expect(body.code).toBe("ABCD-EFGH");
    expect(body.name).toMatch(/ on /);
  });

  it("explains a wrong code", async () => {
    stubApi({
      "GET /auth/status": { body: status() },
      "POST /auth/pair": {
        status: 403,
        body: {
          error: { code: "pairing_code_invalid", message: "That code is wrong or has expired." },
        },
      },
    });
    show(<AuthGate>Library</AuthGate>);
    await userEvent.type(await screen.findByLabelText("Pairing code"), "WRONGCODE");
    await userEvent.click(screen.getByRole("button", { name: "Pair" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("wrong or has expired");
  });

  it("returns to the pairing screen when the device is unpaired", async () => {
    let trusted = true;
    stubApi({
      "GET /auth/status": () =>
        new Response(JSON.stringify(status({ trusted })), {
          headers: { "Content-Type": "application/json" },
        }),
    });
    show(<AuthGate>Library</AuthGate>);
    expect(await screen.findByText("Library")).toBeVisible();
    trusted = false;
    window.dispatchEvent(new Event(PAIRING_REQUIRED));
    expect(await screen.findByRole("heading", { name: "Pair this device" })).toBeVisible();
  });
});

describe("Devices", () => {
  it("is hidden while LAN access is off", async () => {
    stubApi({
      "GET /auth/status": { body: status({ lan_enabled: false, trusted: true, local: true }) },
    });
    const { container } = show(<DevicesSection />);
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });

  it("creates a pairing code and unpairs a device after confirming", async () => {
    const calls = stubApi({
      "GET /auth/status": { body: status({ trusted: true, local: true }) },
      "GET /auth/devices": {
        body: [
          {
            id: "d0000000-0000-4000-8000-000000000001",
            name: "Living room TV",
            created_at: "2026-11-01T10:00:00Z",
            last_seen_at: "2026-11-08T10:00:00Z",
            last_address: "192.168.1.40",
            current: false,
          },
        ],
      },
      "POST /auth/pairing-codes": {
        status: 201,
        body: { code: "K7Q2-M9XP", expires_at: "2026-11-08T10:10:00Z" },
      },
      "DELETE /auth/devices/d0000000-0000-4000-8000-000000000001": { status: 204 },
    });
    show(<DevicesSection />);
    await userEvent.click(await screen.findByRole("button", { name: "Pair a device" }));
    expect(await screen.findByText("K7Q2-M9XP")).toBeVisible();
    expect(screen.getByText(/192.168.1.40/)).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Unpair" }));
    const dialog = screen.getByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Unpair" }));
    await waitFor(() =>
      expect(calls.some((c) => c.key.startsWith("DELETE /auth/devices/"))).toBe(true),
    );
  });
});

const MIB = 1024 * 1024;
const GIB = 1024 * MIB;

describe("Storage", () => {
  it("shows usage, keeps what's playing, and clears after confirming", async () => {
    const calls = stubApi({
      "GET /cache": {
        body: {
          media_bytes: 600 * MIB,
          conversion_bytes: 20 * MIB,
          artwork_bytes: 2 * MIB,
          backup_bytes: 0,
          limit_bytes: 1024 * MIB,
          default_limit_bytes: 1024 * MIB,
          limit_is_default: true,
          sources: [
            {
              source_id: "a",
              name: "Film.2020",
              title: "A Film",
              bytes: 400 * MIB,
              active: true,
              last_used: "2026-11-08T10:00:00Z",
            },
            {
              source_id: "b",
              name: null,
              title: null,
              bytes: 200 * MIB,
              active: false,
              last_used: "2026-10-01T10:00:00Z",
            },
          ],
        },
      },
      "POST /cache/clear": { body: { freed_bytes: 200 * MIB, skipped_in_use: 1 } },
    });
    show(<StorageSection />);
    expect(await screen.findByText("600 MB of 1.0 GB")).toBeVisible();
    expect(screen.getByRole("meter")).toHaveAttribute("aria-valuenow", String(600 * MIB));
    expect(screen.getByText("In use")).toBeVisible();
    expect(screen.getByText("Removed source (data kept)")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Clear all downloaded media" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("watch progress, and settings stay");
    await userEvent.click(within(dialog).getByRole("button", { name: "Clear media" }));
    expect(await screen.findByText(/Freed 200 MB; 1 in use was kept./)).toBeVisible();
    expect(calls.find((c) => c.key === "POST /cache/clear")?.body).toEqual({});
  });

  it("hides sources with nothing downloaded and saves a new limit", async () => {
    const usage = (limit: number, isDefault: boolean) => ({
      media_bytes: 3 * GIB,
      conversion_bytes: 0,
      artwork_bytes: 0,
      backup_bytes: 0,
      limit_bytes: limit,
      default_limit_bytes: 30 * GIB,
      limit_is_default: isDefault,
      sources: [
        {
          source_id: "a",
          name: "Film.2020",
          title: "A Film",
          bytes: 3 * GIB,
          active: false,
          last_used: "2026-11-08T10:00:00Z",
        },
        {
          source_id: "b",
          name: "Never.Played",
          title: "Unplayed Show",
          bytes: 0,
          active: false,
          last_used: "2026-10-01T10:00:00Z",
        },
      ],
    });
    const calls = stubApi({
      "GET /cache": { body: usage(30 * GIB, true) },
      "PUT /cache/limit": { body: usage(10 * GIB, false) },
    });
    show(<StorageSection />);
    expect(await screen.findByText("A Film")).toBeVisible();
    expect(screen.queryByText("Unplayed Show")).toBeNull();
    const input = screen.getByRole("spinbutton", { name: "Cache limit in GB" });
    expect(input).toHaveValue(30);
    await userEvent.clear(input);
    await userEvent.type(input, "10");
    await userEvent.click(screen.getByRole("button", { name: "Save limit" }));
    expect(await screen.findByRole("button", { name: /Use default/ })).toBeVisible();
    expect(calls.find((c) => c.key === "PUT /cache/limit")?.body).toEqual({ limit_gib: 10 });
  });
});

describe("Backups", () => {
  it("backs up with artwork, offers downloads, and deletes after confirming", async () => {
    const backup = {
      name: "frameflow-backup-20261108T100000Z.tar.gz",
      size_bytes: 40_000,
      created_at: "2026-11-08T10:00:00Z",
      app_version: "1.0.0",
      schema_revision: "0004",
      includes: ["database", "torrent-state", "artwork"],
    };
    const calls = stubApi({
      "GET /backups": { body: [backup] },
      "POST /backups": { status: 201, body: backup },
      [`DELETE /backups/${backup.name}`]: { status: 204 },
    });
    show(<BackupsSection />);
    await userEvent.click(await screen.findByLabelText("Include artwork"));
    await userEvent.click(screen.getByRole("button", { name: "Back up now" }));
    await waitFor(() =>
      expect(calls.find((c) => c.key === "POST /backups")?.body).toEqual({ include_artwork: true }),
    );
    const link = screen.getByRole("link", { name: /Download backup/ });
    expect(link).toHaveAttribute("href", `/api/v1/backups/${backup.name}`);
    expect(screen.getByText(/FrameFlow must be stopped first/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    await userEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", { name: "Delete backup" }),
    );
    await waitFor(() => expect(calls.some((c) => c.key.startsWith("DELETE /backups/"))).toBe(true));
  });
});

const result = (overrides: Partial<NetworkResult>): NetworkResult => ({
  name: "TMDB API",
  host: "api.tmdb.org",
  reached: true,
  detail: "HTTP 401",
  milliseconds: 420,
  verdict: "reachable",
  system_dns_works: true,
  doh_works: true,
  ...overrides,
});

describe("Diagnostics", () => {
  it("explains DNS blocking in plain words", () => {
    expect(verdictText(result({ verdict: "dns_blocked_bypassed" }), "auto")).toMatch(
      /DNS blocks it; FrameFlow gets through with DNS over HTTPS/,
    );
    expect(
      verdictText(
        result({ reached: false, verdict: "unreachable", system_dns_works: false }),
        "system",
      ),
    ).toMatch(/METADATA_DNS=auto/);
    expect(
      verdictText(
        result({ reached: false, verdict: "unreachable", detail: "ConnectTimeout" }),
        "auto",
      ),
    ).toBe("Unreachable (ConnectTimeout).");
  });

  it("shows the report and checks connections", async () => {
    const report: Diagnostics = {
      app: {
        version: "1.0.0",
        commit: "abc123def456",
        environment: "production",
        lan_access: false,
      },
      database: { ok: true, schema: "0004", latest: "0004" },
      tools: { ffmpeg: "7.1.5", ffprobe: "7.1.5" },
      torrent_engine: {
        version: "2.1.1.0",
        running: false,
        listening: false,
        listen_port: null,
        active_torrents: 0,
        max_sessions: 2,
      },
      metadata_network: { dns: "auto", proxy: false, doh_error: null },
      providers: [
        {
          id: "tmdb",
          name: "TMDB",
          configured: true,
          paused_after_failures: false,
          api_host: "api.tmdb.org",
        },
      ],
      cache: {
        media_bytes: 0,
        limit_bytes: 30 * 1024 * MIB,
        conversion_bytes: 0,
        artwork_bytes: 0,
        backup_bytes: 0,
        cached_sources: 0,
        evicted_bytes_since_start: 0,
      },
      sessions: [],
      conversion: { enabled: true, max_sessions: 1, running: 0 },
      process: {
        uptime_seconds: 3700,
        memory_bytes: 120 * MIB,
        cpu_seconds: 12,
        child_cpu_seconds: 3,
        open_files: 40,
        threads: 9,
      },
      recent_problems: [
        {
          time: "2026-11-08T10:00:00Z",
          level: "warning",
          event: "provider_failed",
          kind: "timeout",
        },
      ],
    };
    stubApi({
      "GET /health/ready": { body: { status: "ok", version: "1.0.0", checks: [] } },
      "GET /diagnostics": { body: report },
      "POST /diagnostics/network": {
        body: [result({ verdict: "dns_blocked_bypassed", host: "api.themoviedb.org" })],
      },
    });
    show(<DiagnosticsSection />);
    expect(await screen.findByText("FrameFlow 1.0.0 (abc123def456)")).toBeVisible();
    expect(screen.getByText("DNS over HTTPS, system DNS as fallback")).toBeVisible();
    expect(screen.getByText(/TMDB: ready via api.tmdb.org/)).toBeVisible();
    expect(screen.getByText(/Up 1 h 1 min/)).toBeVisible();
    expect(screen.getByText("Recent problems (1)")).toBeVisible();
    expect(screen.getByRole("link", { name: /Download diagnostics/ })).toHaveAttribute(
      "href",
      "/api/v1/diagnostics/export",
    );
    await userEvent.click(screen.getByRole("button", { name: "Check connections" }));
    const check = await screen.findByRole("list", { name: "Connection check" });
    expect(check).toHaveTextContent("FrameFlow gets through with DNS over HTTPS");
  });
});
