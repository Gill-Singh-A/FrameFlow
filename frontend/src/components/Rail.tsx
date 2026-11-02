import { ChevronLeft, ChevronRight } from "lucide-react";
import { useRef, type ReactNode } from "react";

export function RailFrame({ title, children }: { title: string; children: ReactNode }) {
  const scroller = useRef<HTMLDivElement>(null);
  const page = (direction: 1 | -1) => {
    const element = scroller.current;
    element?.scrollBy({ left: direction * element.clientWidth * 0.85, behavior: "smooth" });
  };

  return (
    <section aria-label={title} className="group/rail relative">
      <h2 className="mb-3 px-4 text-xl font-semibold md:px-10">{title}</h2>
      <div className="relative">
        <div
          ref={scroller}
          className="no-scrollbar flex snap-x scroll-px-4 gap-3 overflow-x-auto px-4 pt-1.5 pb-2 md:scroll-px-10 md:gap-4 md:px-10"
        >
          {children}
        </div>
        {(
          [
            [-1, "left-1", ChevronLeft, "Scroll back"],
            [1, "right-1", ChevronRight, "Scroll forward"],
          ] as const
        ).map(([direction, side, Icon, label]) => (
          <button
            key={label}
            type="button"
            tabIndex={-1}
            aria-label={`${label} in ${title}`}
            onClick={() => page(direction)}
            className={`absolute top-1/3 ${side} z-30 hidden size-10 place-items-center rounded-full bg-ink/80 opacity-0 backdrop-blur transition group-hover/rail:opacity-100 hover:bg-glow hover:text-ink md:grid`}
          >
            <Icon aria-hidden className="size-5" />
          </button>
        ))}
      </div>
    </section>
  );
}
