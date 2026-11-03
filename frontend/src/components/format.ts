import type { MediaType } from "../api/types";

export function typeLabel(item: { media_type: MediaType; is_documentary: boolean }): string {
  if (item.media_type === "series") return item.is_documentary ? "Documentary series" : "Series";
  if (item.media_type === "documentary") return "Documentary";
  if (item.media_type === "movie") return "Movie";
  return "Title";
}

export function runtime(seconds: number | null): string | null {
  if (!seconds) return null;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes}m`;
  const remainder = minutes % 60;
  return remainder ? `${Math.floor(minutes / 60)}h ${remainder}m` : `${minutes / 60}h`;
}

const languageNames = new Intl.DisplayNames(["en"], { type: "language" });

// Codes meaning "no particular language", which Intl would render oddly ("root").
const NO_LANGUAGE = new Set(["und", "mul", "zxx", "mis", "root"]);

export function languageName(code: string, fallback = code): string {
  if (!code || NO_LANGUAGE.has(code.toLowerCase())) return fallback;
  try {
    return languageNames.of(code) ?? fallback;
  } catch {
    return fallback;
  }
}

export function longDate(iso: string | null): string | null {
  if (!iso) return null;
  return new Date(`${iso}T00:00:00`).toLocaleDateString("en", {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}
