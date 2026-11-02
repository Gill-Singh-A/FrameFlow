import { Flame, Search } from "lucide-react";
import { Link } from "react-router";
import { useHome } from "../../api/hooks";
import type { Rail } from "../../api/types";
import { LinkButton } from "../../components/Button";
import { Hero } from "../../components/Hero";
import { MediaCard } from "../../components/MediaCard";
import { RailFrame } from "../../components/Rail";
import { EmptyState, ErrorState, PosterSkeleton, cardWidth } from "../../components/States";

function HomeRail({ rail }: { rail: Rail }) {
  if (rail.kind === "genres") {
    return (
      <RailFrame title={rail.title}>
        {rail.genres.map((genre) => (
          <Link
            key={genre.name}
            to={`/genre/${encodeURIComponent(genre.name)}`}
            className="flex h-20 w-44 shrink-0 snap-start items-end justify-between rounded-lg bg-gradient-to-br from-raised to-surface p-3 ring-1 ring-paper/5 transition hover:ring-glow/50"
          >
            <span className="font-display font-medium">{genre.name}</span>
            <span aria-label={`${genre.count} titles`} className="text-xs text-faint">
              {genre.count}
            </span>
          </Link>
        ))}
      </RailFrame>
    );
  }
  return (
    <RailFrame title={rail.title}>
      {rail.items.map((item) => (
        <MediaCard key={item.id} item={item} className={cardWidth} />
      ))}
    </RailFrame>
  );
}

function HomeSkeleton() {
  return (
    <div aria-busy aria-label="Loading" data-testid="home-skeleton">
      <div className="skeleton h-[70svh] w-full md:h-[80svh]" />
      <div className="-mt-10 flex gap-4 overflow-hidden px-4 md:px-10">
        {Array.from({ length: 8 }, (_, index) => (
          <PosterSkeleton key={index} className={cardWidth} />
        ))}
      </div>
    </div>
  );
}

export function HomePage() {
  const { data, error, isPending, refetch } = useHome();

  if (isPending) return <HomeSkeleton />;
  if (error) {
    return (
      <div className="pt-24">
        <ErrorState error={error} onRetry={() => void refetch()} />
      </div>
    );
  }

  if (data.library_size === 0) {
    return (
      <div className="pt-24">
        <EmptyState icon={Flame} title="Your library is empty">
          <p>Search for a movie or series to add its details, artwork, and episodes.</p>
          <LinkButton variant="primary" to="/search">
            <Search aria-hidden className="size-4" /> Find something to add
          </LinkButton>
        </EmptyState>
      </div>
    );
  }

  return (
    <>
      {data.featured ? <Hero item={data.featured} /> : <div className="h-20" />}
      <div className={`relative z-10 space-y-8 pb-12 ${data.featured ? "-mt-8" : ""}`}>
        {data.rails.map((rail) => (
          <HomeRail key={rail.id} rail={rail} />
        ))}
      </div>
    </>
  );
}
