import { Check, MonitorPlay, X } from "lucide-react";
import { useState } from "react";
import type { Delivery, ProfileId, Tracks } from "../../api/types";

export type QualityChoice = "direct" | ProfileId;

export function QualityMenu({
  tracks,
  delivery,
  directPossible,
  onChoose,
}: {
  tracks: Tracks | undefined;
  delivery: Delivery;
  directPossible: boolean | null;
  onChoose: (choice: QualityChoice) => void;
}) {
  const [open, setOpen] = useState(false);
  const current: QualityChoice | null =
    delivery.mode === "direct" ? "direct" : (delivery.profile ?? null);
  const qualities = tracks?.qualities ?? [];
  const directReason =
    directPossible === false
      ? (tracks?.direct_play?.reason ?? "This browser can't play the original file.")
      : null;

  const choose = (choice: QualityChoice) => {
    setOpen(false);
    if (choice !== current) onChoose(choice);
  };

  return (
    <>
      <button
        type="button"
        aria-label="Quality"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className="rounded-full p-2 transition hover:bg-paper/15"
      >
        <MonitorPlay aria-hidden className="size-5" />
      </button>
      {open && (
        <div
          role="dialog"
          aria-label="Quality"
          className="absolute right-4 bottom-24 z-20 w-[min(20rem,calc(100vw-2rem))] space-y-1 rounded-xl bg-ink/95 p-3 text-sm ring-1 ring-line"
        >
          <div className="mb-1 flex items-center justify-between">
            <p className="font-display font-semibold">Quality</p>
            <button type="button" aria-label="Close quality" onClick={() => setOpen(false)}>
              <X aria-hidden className="size-4" />
            </button>
          </div>
          <Option
            label="Original (direct play)"
            detail={directReason ?? "The file as it is, with no conversion."}
            selected={current === "direct"}
            disabled={directPossible === false}
            onClick={() => choose("direct")}
          />
          {qualities.map((quality) => (
            <Option
              key={quality.id}
              label={`${quality.label} (converted)`}
              detail="Converted on this server. Uses its CPU while you watch."
              selected={current === quality.id}
              onClick={() => choose(quality.id)}
            />
          ))}
          {tracks && !tracks.conversion_available && (
            <p className="p-2 text-xs text-faint">Conversion is turned off on this server.</p>
          )}
          {tracks?.probe !== "ready" && tracks?.probe !== "failed" && (
            <p className="p-2 text-xs text-faint">Reading the file's format…</p>
          )}
        </div>
      )}
    </>
  );
}

function Option({
  label,
  detail,
  selected,
  disabled = false,
  onClick,
}: {
  label: string;
  detail: string;
  selected: boolean;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      role="menuitemradio"
      aria-checked={selected}
      disabled={disabled}
      onClick={onClick}
      className="flex w-full items-start gap-2 rounded-lg p-2 text-left hover:bg-raised disabled:opacity-50 disabled:hover:bg-transparent"
    >
      <Check aria-hidden className={`mt-0.5 size-4 shrink-0 ${selected ? "" : "invisible"}`} />
      <span>
        <span className="block">{label}</span>
        <span className="block text-xs text-faint">{detail}</span>
      </span>
    </button>
  );
}
