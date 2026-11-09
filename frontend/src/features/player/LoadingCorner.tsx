import { LoaderCircle } from "lucide-react";

/**
 * Loading and buffering, shown the way games do it: a small spinner in the bottom
 * corner that never covers the picture. It lifts above the control bar while that
 * is on screen.
 */
export function LoadingCorner({
  label,
  detail,
  hint,
  lifted,
}: {
  label: string;
  detail?: string | null;
  hint?: string | null;
  lifted: boolean;
}) {
  return (
    <div
      role="status"
      className={`pointer-events-none absolute right-4 z-10 flex max-w-[min(20rem,calc(100vw-2rem))] items-center gap-3 rounded-xl bg-ink/70 px-3 py-2 text-right backdrop-blur-sm transition-[bottom] duration-300 ${
        lifted ? "bottom-24" : "bottom-6"
      }`}
    >
      <span className="flex min-w-0 flex-col gap-0.5">
        <span className="truncate text-sm font-medium">{label}</span>
        {detail && <span className="truncate text-xs text-muted">{detail}</span>}
        {hint && <span className="text-xs text-balance text-faint">{hint}</span>}
      </span>
      <LoaderCircle aria-hidden className="size-6 shrink-0 animate-spin text-glow" />
    </div>
  );
}
