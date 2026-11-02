import { CloudOff, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { Button } from "./Button";

export function EmptyState({
  icon: Icon,
  title,
  children,
}: {
  icon: LucideIcon;
  title: string;
  children?: ReactNode;
}) {
  return (
    <div className="rise mx-auto flex max-w-md flex-col items-center gap-3 px-4 py-20 text-center">
      <div className="grid size-16 place-items-center rounded-full bg-glow/10 shadow-[0_0_60px_-10px] shadow-glow/50">
        <Icon aria-hidden className="size-7 text-glow" />
      </div>
      <h2 className="text-2xl font-semibold">{title}</h2>
      <div className="flex flex-col items-center gap-4 text-muted">{children}</div>
    </div>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const message = error instanceof Error ? error.message : "Something went wrong.";
  return (
    <div role="alert">
      <EmptyState icon={CloudOff} title="That didn't load">
        <p>{message}</p>
        {onRetry && <Button onClick={onRetry}>Try again</Button>}
      </EmptyState>
    </div>
  );
}

export function PosterSkeleton({ className = "" }: { className?: string }) {
  return (
    <div className={className}>
      <div className="skeleton aspect-[2/3] rounded-lg" />
      <div className="skeleton mt-2 h-3.5 w-4/5 rounded" />
      <div className="skeleton mt-1.5 h-3 w-1/2 rounded" />
    </div>
  );
}

export const cardWidth = "w-36 shrink-0 snap-start sm:w-40 lg:w-48";

export const gridClass =
  "grid grid-cols-2 gap-x-3 gap-y-6 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 2xl:grid-cols-7";

export function GridSkeleton() {
  return (
    <div className={gridClass} data-testid="grid-skeleton" aria-busy aria-label="Loading">
      {Array.from({ length: 12 }, (_, index) => (
        <PosterSkeleton key={index} />
      ))}
    </div>
  );
}
