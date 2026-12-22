import { useDecideException, useDecideExceptions, type ExceptionAction } from "../../api/review";
import type { ExceptionRow } from "../../api/types";
import { DecisionDialog } from "../../components/DecisionDialog";
import { useToast } from "../../components/toastContext";
import { plural } from "../../lib/format";
import { exceptionText } from "../../lib/reviewLabels";

/** What Approve and Reject mean. Said in every dialog, because the words alone are easy to mix up. */
export function Meaning({ decision, type }: { decision: "approve" | "reject"; type?: string }) {
  const text = type ? exceptionText(type) : null;
  return decision === "approve" ? (
    <p>
      <strong>Approve means: this is fine.</strong>{" "}
      {text
        ? `You checked it, and ${text.fine}. It leaves the list of open exceptions.`
        : "You checked each of them, and they are in order. They leave the list of open exceptions."}
    </p>
  ) : (
    <p>
      <strong>Reject means: this is a real problem.</strong>{" "}
      {text
        ? `You confirm that ${text.problem}. It is kept as a confirmed problem and leaves the open list.`
        : "You confirm that each of them needs to be fixed. They are kept as confirmed problems and leave the open list."}
    </p>
  );
}

const noteHints = {
  approve: "Say why it is fine, for example “two separate orders”.",
  reject: "Say what is wrong and who follows it up.",
  reopen: "Say why it needs another look.",
};

type ExceptionDialogProps = {
  exception: Pick<ExceptionRow, "id" | "batch_id" | "exception_type" | "resolved_by">;
  action: ExceptionAction;
  onClose: () => void;
  /** Called once the decision is stored, before the dialog closes. */
  onDone?: () => void;
};

export function ExceptionDialog({ exception, action, onClose, onDone }: ExceptionDialogProps) {
  const decide = useDecideException(exception.batch_id);
  const toast = useToast();
  const titles = {
    approve: "Accept this as fine?",
    reject: "Confirm this as a problem?",
    reopen: "Reopen this exception?",
  };
  const done = {
    approve: "Approved: accepted as fine",
    reject: "Rejected: confirmed as a problem",
    reopen: "Exception reopened",
  };
  return (
    <DecisionDialog
      title={titles[action]}
      confirmLabel={action === "approve" ? "Approve" : action === "reject" ? "Reject" : "Reopen"}
      danger={action === "reject"}
      noteRequired
      noteHint={noteHints[action]}
      busy={decide.isPending}
      error={decide.error}
      onClose={onClose}
      onConfirm={(note) =>
        decide.mutate(
          { id: exception.id, action, note },
          {
            onSuccess: () => {
              toast(done[action]);
              onDone?.();
              onClose();
            },
          },
        )
      }
    >
      {action === "reopen" ? (
        <p>
          It goes back to the list of open exceptions.
          {exception.resolved_by &&
            ` The decision of ${exception.resolved_by.display_name} stays in the history.`}
        </p>
      ) : (
        <Meaning decision={action} type={exception.exception_type} />
      )}
    </DecisionDialog>
  );
}

type BulkDialogProps = {
  batchId: number;
  ids: number[];
  decision: "approve" | "reject";
  onDone: () => void;
  onClose: () => void;
};

/** One note for many exceptions. All are decided, or none. */
export function BulkDialog({ batchId, ids, decision, onDone, onClose }: BulkDialogProps) {
  const decide = useDecideExceptions(batchId);
  const toast = useToast();
  const what = plural(ids.length, "exception");
  return (
    <DecisionDialog
      title={decision === "approve" ? `Accept ${what} as fine?` : `Confirm ${what} as problems?`}
      confirmLabel={decision === "approve" ? "Approve" : "Reject"}
      danger={decision === "reject"}
      noteRequired
      noteHint={`${noteHints[decision]} The same note is kept with each of them.`}
      busy={decide.isPending}
      error={decide.error}
      onClose={onClose}
      onConfirm={(note) =>
        decide.mutate(
          { ids, decision: decision === "approve" ? "APPROVE" : "REJECT", note },
          {
            onSuccess: ({ decided }) => {
              toast(
                `${plural(decided, "exception")} ${decision === "approve" ? "approved" : "rejected"}`,
              );
              onDone();
            },
          },
        )
      }
    >
      <Meaning decision={decision} />
    </DecisionDialog>
  );
}
