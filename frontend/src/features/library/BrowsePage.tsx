import { Search } from "lucide-react";
import { useParams } from "react-router";
import { useBrowse } from "../../api/hooks";
import type { Card, TypeFilter } from "../../api/types";
import { LinkButton } from "../../components/Button";
import { MediaCard } from "../../components/MediaCard";
import { EmptyState, ErrorState, GridSkeleton, gridClass } from "../../components/States";

export function CardGrid({ items }: { items: Card[] }) {
  return (
    <div className={gridClass}>
      {items.map((item) => (
        <MediaCard key={item.id} item={item} />
      ))}
    </div>
  );
}

function Browse({
  filters,
  title,
  empty,
}: {
  filters: { type?: TypeFilter; genre?: string };
  title: string;
  empty: string;
}) {
  const { data, error, isPending, refetch } = useBrowse(filters);
  return (
    <div className="px-4 pt-24 pb-12 md:px-10">
      <h1 className="mb-6 text-3xl font-bold tracking-tight">{title}</h1>
      {isPending && <GridSkeleton />}
      {error && <ErrorState error={error} onRetry={() => void refetch()} />}
      {data && data.items.length === 0 && (
        <EmptyState icon={Search} title="Nothing here yet">
          <p>{empty}</p>
          <LinkButton variant="primary" to="/search">
            Find something to add
          </LinkButton>
        </EmptyState>
      )}
      {data && data.items.length > 0 && <CardGrid items={data.items} />}
    </div>
  );
}

export function BrowsePage({
  type,
  title,
  empty,
}: {
  type: TypeFilter;
  title: string;
  empty: string;
}) {
  return <Browse filters={{ type }} title={title} empty={empty} />;
}

export function GenrePage() {
  const { name = "" } = useParams();
  return <Browse filters={{ genre: name }} title={name} empty="No titles in your library match." />;
}
