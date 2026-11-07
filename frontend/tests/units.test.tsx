import { fireEvent, render, screen } from "@testing-library/react";
import { nextUpLead } from "../src/features/player/NextEpisode";
import { describe, expect, it } from "vitest";
import { ApiError, api, query } from "../src/api/client";
import { Artwork } from "../src/components/Artwork";
import { languageName, longDate, runtime, typeLabel } from "../src/components/format";
import { stubApi } from "./helpers";

describe("format", () => {
  it("formats runtimes", () => {
    expect(runtime(null)).toBeNull();
    expect(runtime(2700)).toBe("45m");
    expect(runtime(7200)).toBe("2h");
    expect(runtime(8160)).toBe("2h 16m");
  });

  it("labels documentary films and series distinctly", () => {
    expect(typeLabel({ media_type: "series", is_documentary: true })).toBe("Documentary series");
    expect(typeLabel({ media_type: "documentary", is_documentary: true })).toBe("Documentary");
  });

  it("names languages and tolerates bad codes", () => {
    expect(languageName("fr")).toBe("French");
    expect(languageName("eng")).toBe("English");
    expect(languageName("und", "Track 1")).toBe("Track 1");
    expect(languageName("", "Track 2")).toBe("Track 2");
    expect(languageName("not a code")).toBe("not a code");
  });

  it("does not shift dates across time zones", () => {
    expect(longDate("2006-03-05")).toBe("Mar 5, 2006");
  });
});

describe("api client", () => {
  it("omits empty query values", () => {
    expect(query({ q: "a b", type: null, year: undefined, page: 2, genre: "" })).toBe(
      "?q=a+b&page=2",
    );
  });

  it("surfaces the server's error code and message", async () => {
    stubApi({
      "GET /x": {
        status: 503,
        body: { error: { code: "provider_unavailable", message: "Down." } },
      },
    });
    const failure = await api("/x").catch((error: unknown) => error);
    expect(failure).toBeInstanceOf(ApiError);
    expect(failure).toMatchObject({ code: "provider_unavailable", message: "Down.", status: 503 });
  });

  it("explains an unreachable server", async () => {
    stubApi({ "GET /x": () => Promise.reject(new TypeError("Failed to fetch")) });
    await expect(api("/x")).rejects.toMatchObject({ code: "network_error" });
  });

  it("does not treat cancellation as a failure", async () => {
    const abort = new DOMException("gone", "AbortError");
    stubApi({ "GET /x": () => Promise.reject(abort) });
    await expect(api("/x")).rejects.toBe(abort);
  });

  it("handles non-JSON error bodies", async () => {
    stubApi({ "GET /x": { status: 400 } });
    const raw = new Response("<html>", { status: 502 });
    (
      globalThis.fetch as unknown as { mockResolvedValueOnce(v: Response): void }
    ).mockResolvedValueOnce(raw);
    await expect(api("/x")).rejects.toMatchObject({ status: 502 });
  });
});

describe("Artwork", () => {
  it("falls back to a titled placeholder on load failure", () => {
    const { container } = render(<Artwork src="/x.jpg" title="Nosferatu" />);
    fireEvent.error(container.querySelector("img") as HTMLImageElement);
    expect(screen.getByTestId("artwork-placeholder")).toHaveTextContent("Nosferatu");
  });

  it("uses the placeholder when there is no artwork", () => {
    render(<Artwork src={null} title="Metropolis" />);
    expect(screen.getByText("Metropolis")).toBeInTheDocument();
  });
});

describe("nextUpLead", () => {
  it("is 30 seconds for an episode and shrinks for short videos", () => {
    expect(nextUpLead(48 * 60)).toBe(30);
    expect(nextUpLead(120)).toBe(18);
    expect(nextUpLead(24)).toBe(5);
  });
});
