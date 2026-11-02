import { Bookmark } from "lucide-react";
import { useMyList } from "../../api/hooks";
import { LinkButton } from "../../components/Button";
import { EmptyState, ErrorState, GridSkeleton } from "../../components/States";
import { CardGrid } from "./BrowsePage";

export function MyListPage() {
  const { data, error, isPending, refetch } = useMyList();
  return (
    <div className="px-4 pt-24 pb-12 md:px-10">
      <h1 className="mb-6 text-3xl font-bold tracking-tight">My List</h1>
      {isPending && <GridSkeleton />}
      {error && <ErrorState error={error} onRetry={() => void refetch()} />}
      {data?.length === 0 && (
        <EmptyState icon={Bookmark} title="Your list is empty">
          <p>Add titles you want to come back to.</p>
          <LinkButton to="/">Browse your library</LinkButton>
        </EmptyState>
      )}
      {data && data.length > 0 && <CardGrid items={data} />}
    </div>
  );
}
