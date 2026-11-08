import { useRemoveMedia } from "../api/hooks";
import { Button } from "./Button";
import { Modal } from "./Modal";

/** Confirms removing a title from the library. Shared by title pages and cards. */
export function RemoveTitleDialog({
  id,
  title,
  open,
  onOpenChange,
  onRemoved,
}: {
  id: string;
  title: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onRemoved?: () => void;
}) {
  const remove = useRemoveMedia();
  return (
    <Modal
      open={open}
      onOpenChange={(next) => {
        onOpenChange(next);
        if (!next) remove.reset();
      }}
      title={`Remove ${title}?`}
      description="This deletes its details, My List entry, and watch progress from FrameFlow. Its sources and any downloaded media stay, under Settings → Manage sources. It can't be undone."
    >
      {remove.isError && (
        <p role="alert" className="text-sm text-danger">
          {remove.error.message}
        </p>
      )}
      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={() => onOpenChange(false)}>
          Keep
        </Button>
        <Button
          variant="danger"
          disabled={remove.isPending}
          onClick={() =>
            remove.mutate(id, {
              onSuccess: () => {
                onOpenChange(false);
                onRemoved?.();
              },
            })
          }
        >
          Remove from library
        </Button>
      </div>
    </Modal>
  );
}
