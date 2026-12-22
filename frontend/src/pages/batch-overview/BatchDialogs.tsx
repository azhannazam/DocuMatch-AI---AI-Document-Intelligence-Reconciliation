import { useNavigate } from "react-router";
import { ApiError } from "../../api/client";
import { useBatchTransition, useDeleteBatch } from "../../api/hooks";
import { useCloseBatch } from "../../api/review";
import type { BatchDetail } from "../../api/types";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { useToast } from "../../components/toastContext";
import { plural } from "../../lib/format";

type CloseDialogProps = { batch: BatchDetail; onClose: () => void };

/** Closing with open exceptions needs a second, explicit "yes", with their number. */
export function CloseDialog({ batch, onClose }: CloseDialogProps) {
  const close = useCloseBatch(batch.id);
  const toast = useToast();
  // The server may know of exceptions that this page has not loaded yet.
  const refused = close.error instanceof ApiError && close.error.code === "OPEN_EXCEPTIONS";
  // Reloaded after a refusal, so the number is the server's.
  const count = batch.open_exceptions;
  const open = count > 0 || refused;
  return (
    <ConfirmDialog
      title="Close this batch?"
      confirmLabel={open ? "Close anyway" : "Close batch"}
      busy={close.isPending}
      error={refused ? null : close.error}
      onClose={onClose}
      onConfirm={() =>
        close.mutate(open, {
          onSuccess: () => {
            toast("Batch closed");
            onClose();
          },
        })
      }
    >
      {open && (
        <p className="rounded-md border-l-4 border-warn-dot bg-warn-soft px-3 py-2">
          <strong>
            {count > 0
              ? `${plural(count, "exception is", "exceptions are")} still open.`
              : "Some exceptions are still open."}
          </strong>{" "}
          They stay open in the closed batch and in its reports. Decide them first if they should
          not.
        </p>
      )}
      <p>Its details and documents become read-only. Only an admin can reopen it.</p>
    </ConfirmDialog>
  );
}

export function ReopenDialog({ batchId, onClose }: { batchId: number; onClose: () => void }) {
  const transition = useBatchTransition(batchId);
  const toast = useToast();
  return (
    <ConfirmDialog
      title="Reopen this batch?"
      confirmLabel="Reopen batch"
      busy={transition.isPending}
      error={transition.error}
      onClose={onClose}
      onConfirm={() =>
        transition.mutate("reopen", {
          onSuccess: () => {
            toast("Batch reopened");
            onClose();
          },
        })
      }
    >
      <p>People can change its details and documents again.</p>
    </ConfirmDialog>
  );
}

export function DeleteBatchDialog({ batch, onClose }: { batch: BatchDetail; onClose: () => void }) {
  const remove = useDeleteBatch(batch.id);
  const navigate = useNavigate();
  const toast = useToast();
  const { total } = batch.documents;
  return (
    <ConfirmDialog
      title={`Delete “${batch.name}”?`}
      confirmLabel="Delete batch"
      danger
      busy={remove.isPending}
      error={remove.error}
      onClose={onClose}
      onConfirm={() =>
        remove.mutate(undefined, {
          onSuccess: () => {
            toast("Batch deleted");
            void navigate("/batches", { replace: true });
          },
        })
      }
    >
      <p>
        {total > 0
          ? `This also deletes ${plural(total, "document")} and the stored files.`
          : "The batch is empty."}{" "}
        It cannot be undone.
      </p>
    </ConfirmDialog>
  );
}
