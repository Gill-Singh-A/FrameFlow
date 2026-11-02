import { Check, Plus } from "lucide-react";
import { useToggleMyList } from "../api/hooks";
import { Button } from "./Button";

export function MyListButton({
  id,
  inList,
  title,
}: {
  id: string;
  inList: boolean;
  title: string;
}) {
  const toggle = useToggleMyList();
  const label = inList ? "In My List" : "My List";
  return (
    <span className="inline-flex flex-col gap-1">
      <Button
        aria-pressed={inList}
        aria-label={`${inList ? "Remove" : "Add"} ${title} ${inList ? "from" : "to"} My List`}
        disabled={toggle.isPending}
        onClick={() => toggle.mutate({ id, inList: !inList })}
      >
        {inList ? (
          <Check aria-hidden className="size-4" />
        ) : (
          <Plus aria-hidden className="size-4" />
        )}
        {label}
      </Button>
      {toggle.isError && (
        <span role="alert" className="text-xs text-danger">
          Could not update My List.
        </span>
      )}
    </span>
  );
}
