import { Captions, Minus, Plus, X } from "lucide-react";
import { useState } from "react";
import type { Delivery, Tracks } from "../../api/types";
import { languageName } from "../../components/format";

export type CueSize = "small" | "medium" | "large";

export function SubtitleMenu({
  tracks,
  selected,
  onSelect,
  delay,
  onDelay,
  size,
  onSize,
  delivery,
  onAudio,
}: {
  tracks: Tracks | undefined;
  delivery: Delivery | undefined;
  /** Picks an audio track by its position among the file's audio tracks. */
  onAudio: (position: number) => void;
  selected: string | null;
  onSelect: (id: string | null) => void;
  delay: number;
  onDelay: (seconds: number) => void;
  size: CueSize;
  onSize: (size: CueSize) => void;
}) {
  const [open, setOpen] = useState(false);
  const subtitles = tracks?.subtitles ?? [];
  const audio = tracks?.audio ?? [];
  const converting = delivery?.mode === "hls";
  const defaultAudio = Math.max(
    audio.findIndex((track) => track.default),
    0,
  );
  const playingAudio = converting ? (delivery?.audio_stream ?? defaultAudio) : defaultAudio;
  const canChooseAudio = tracks?.audio_switching === "conversion";

  return (
    <>
      <button
        type="button"
        aria-label="Subtitles and audio"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className={`rounded-full p-2 transition hover:bg-paper/15 ${selected ? "text-glow" : ""}`}
      >
        <Captions aria-hidden className="size-5" />
      </button>
      {open && (
        <div
          role="dialog"
          aria-label="Subtitles and audio"
          className="absolute right-4 bottom-24 z-20 max-h-[60vh] w-[min(22rem,calc(100vw-2rem))] space-y-3 overflow-y-auto rounded-xl bg-ink/95 p-3 text-sm ring-1 ring-line"
        >
          <div className="flex items-center justify-between">
            <p className="font-display font-semibold">Subtitles</p>
            <button type="button" aria-label="Close subtitles" onClick={() => setOpen(false)}>
              <X aria-hidden className="size-4" />
            </button>
          </div>
          <div role="radiogroup" aria-label="Subtitle track" className="space-y-1">
            {[
              { id: null, label: "Off", available: true, reason: null, requires_conversion: false },
              ...subtitles,
            ].map((track) => {
              const note =
                track.reason ??
                (track.requires_conversion && !converting
                  ? "Shown through conversion; choosing it switches playback."
                  : null);
              return (
                <label
                  key={track.id ?? "off"}
                  className={`flex items-start gap-2 rounded-lg p-2 ${
                    track.available ? "hover:bg-raised" : "opacity-60"
                  }`}
                >
                  <input
                    type="radio"
                    name="subtitle"
                    className="mt-0.5 accent-glow"
                    checked={selected === track.id}
                    disabled={!track.available}
                    onChange={() => onSelect(track.id)}
                  />
                  <span>
                    <span className="block">
                      {"language" in track && track.language
                        ? languageName(track.language)
                        : track.label}
                    </span>
                    {note && <span className="block text-xs text-faint">{note}</span>}
                  </span>
                </label>
              );
            })}
            {tracks?.probe !== "ready" && tracks?.probe !== "failed" && (
              <p className="p-2 text-xs text-faint">Looking for tracks inside the file…</p>
            )}
          </div>

          {selected && (
            <div className="space-y-2 border-t border-line pt-3">
              <div className="flex items-center justify-between">
                <span>Delay</span>
                <span className="flex items-center gap-2">
                  <button
                    type="button"
                    aria-label="Show subtitles earlier"
                    onClick={() => onDelay(Math.round((delay - 0.25) * 100) / 100)}
                    className="rounded bg-raised p-1"
                  >
                    <Minus aria-hidden className="size-3" />
                  </button>
                  <span className="w-14 text-center font-mono tabular-nums">
                    {delay > 0 ? "+" : ""}
                    {delay.toFixed(2)}s
                  </span>
                  <button
                    type="button"
                    aria-label="Show subtitles later"
                    onClick={() => onDelay(Math.round((delay + 0.25) * 100) / 100)}
                    className="rounded bg-raised p-1"
                  >
                    <Plus aria-hidden className="size-3" />
                  </button>
                </span>
              </div>
              <div role="radiogroup" aria-label="Subtitle size" className="flex gap-1">
                {(["small", "medium", "large"] as const).map((option) => (
                  <button
                    key={option}
                    type="button"
                    role="radio"
                    aria-checked={size === option}
                    onClick={() => onSize(option)}
                    className={`flex-1 rounded-lg px-2 py-1 capitalize ${
                      size === option ? "bg-glow text-ink" : "bg-raised"
                    }`}
                  >
                    {option}
                  </button>
                ))}
              </div>
            </div>
          )}

          <div className="space-y-1 border-t border-line pt-3">
            <p className="font-display font-semibold">Audio</p>
            {audio.length === 0 && (
              <p className="text-xs text-faint">
                {tracks?.probe === "failed" ? "The audio tracks couldn't be read." : "One track."}
              </p>
            )}
            <div role="radiogroup" aria-label="Audio track" className="space-y-1">
              {audio.map((track, position) => (
                <label
                  key={track.index}
                  className={`flex items-start gap-2 rounded-lg p-2 ${
                    canChooseAudio ? "hover:bg-raised" : ""
                  }`}
                >
                  <input
                    type="radio"
                    name="audio"
                    className="mt-0.5 accent-glow"
                    checked={playingAudio === position}
                    disabled={!canChooseAudio}
                    onChange={() => onAudio(position)}
                  />
                  <span className="flex-1">
                    {languageName(track.language ?? "", `Track ${position + 1}`)}
                    {track.title && <span className="text-faint"> · {track.title}</span>}
                  </span>
                  <span className="text-xs text-faint">{track.codec}</span>
                </label>
              ))}
            </div>
            {canChooseAudio && !converting && (
              <p className="text-xs text-faint">
                Browsers play only the first track, so choosing another one switches to conversion.
              </p>
            )}
            {tracks?.audio_switching === "unavailable" && (
              <p className="text-xs text-faint">
                Choosing another audio track needs conversion, which is turned off.
              </p>
            )}
          </div>
        </div>
      )}
    </>
  );
}
