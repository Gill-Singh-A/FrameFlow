import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { vi } from "vitest";
import { AppRoutes } from "../src/app/App";
import type { Card } from "../src/api/types";

type Reply = { status?: number; body?: unknown } | (() => Response | Promise<Response>);
export type Routes = Record<string, Reply>;

/** Stubs fetch by "METHOD /path" (path without /api/v1 and query). Unknown routes fail the test. */
export function stubApi(routes: Routes) {
  const calls: { key: string; url: string; body: unknown }[] = [];
  const fetchMock = vi.fn(async (input: string, init?: RequestInit) => {
    const url = new URL(input, "http://localhost");
    const key = `${init?.method ?? "GET"} ${url.pathname.replace("/api/v1", "")}`;
    calls.push({ key, url: url.search, body: init?.body ? JSON.parse(String(init.body)) : null });
    const reply = routes[key];
    if (reply === undefined) throw new Error(`Unexpected request: ${key}`);
    if (typeof reply === "function") return reply();
    return new Response(reply.status === 204 ? null : JSON.stringify(reply.body ?? {}), {
      status: reply.status ?? 200,
      headers: { "Content-Type": "application/json" },
    });
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

export function renderAt(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

export function card(overrides: Partial<Card> = {}): Card {
  return {
    id: "11111111-1111-4111-8111-111111111111",
    media_type: "movie",
    is_documentary: false,
    title: "Sherlock Jr.",
    year: 1924,
    overview: "A projectionist dreams.",
    genres: ["Comedy"],
    poster_url: "/api/v1/artwork/tmdb/w500/a.jpg",
    backdrop_url: "/api/v1/artwork/tmdb/w1280/b.jpg",
    in_my_list: false,
    progress: null,
    ...overrides,
  };
}
