import { X } from "lucide-react";
import { ApiError } from "../../api/client";
import { useDecideMatch, type MatchDecision } from "../../api/review";
import type { Match } from "../../api/types";
import { DecisionDialog } from "../../components/DecisionDialog";
import { failedGates } from "../../components/RuleCheckList";
import { useToast } from "../../components/toastContext";
import { ruleName } from "../../lib/reviewLabels";

export type MatchAction = "approve" | "reject" | "unmatch";

type MatchDialogProps = { match: Match; action: MatchAction; onClose: () => void };

/** The rules that failed, from a 422 answer or from the match itself. */
export function brokenRules(match: Pick<Match, "rule_checks">, error: unknown) {
  if (error instanceof ApiError && error.code === "RULE_VIOLATION_REQUIRES_JUSTIFICATION") {
    // The specification names the rule `rule`; the contract keeps the envelope's `field`.
    const details = error.details as { field?: string; rule?: string; issue: string }[];
    if (details.length > 0) {
      return details.map(({ field, rule, issue }) => ({
        rule: field ?? rule ?? "",
        detail: issue,
      }));
    }
  }
  return failedGates(match.rule_checks);
}

export const needsJustification = (error: unknown) =>
  error instanceof ApiError && error.status === 422;

export function BrokenRules({ rules }: { rules: { rule: string; detail: string }[] }) {
  return (
    <ul className="flex flex-col gap-1 rounded-md bg-bad-soft px-3 py-2">
      {rules.map(({ rule, detail }) => (
        <li key={rule + detail} className="flex gap-2">
          <X aria-hidden className="mt-0.5 size-4 shrink-0 text-bad" />
          <span>
            <span className="font-medium">{ruleName(rule)}</span>
            <span className="sr-only">: failed</span>
            {detail && <span className="text-muted"> – {detail}</span>}
          </span>
        </li>
      ))}
    </ul>
  );
}

const toasts: Record<MatchAction, string> = {
  approve: "Match approved",
  reject: "Match rejected",
  unmatch: "Match removed",
};

/** Approve, Reject or Unmatch one match. Each waits for the server before anything changes. */
export function MatchDialog({ match, action, onClose }: MatchDialogProps) {
  const decide = useDecideMatch(match.batch_id);
  const toast = useToast();
  const asked = needsJustification(decide.error);
  const justify = action === "approve" && (!match.all_gates_passed || asked);

  const send = (note: string) => {
    const decision: MatchDecision =
      action === "unmatch"
        ? { action, id: match.id, status: match.status }
        : action === "reject"
          ? { action, id: match.id, note }
          : { action, id: match.id, note: note || undefined };
    decide.mutate(decision, {
      onSuccess: () => {
        toast(match.status === "REJECTED" ? "Rejection undone" : toasts[action]);
        onClose();
      },
    });
  };

  const shared = {
    busy: decide.isPending,
    error: asked ? null : decide.error,
    onConfirm: send,
    onClose,
  };

  if (action === "reject") {
    return (
      <DecisionDialog
        {...shared}
        title="Reject this match?"
        confirmLabel="Reject"
        danger
        noteRequired
        noteHint="Say why they do not belong together, for example “different order”."
      >
        <p>
          The invoice and the payment become unmatched again, and this pair is not suggested again.
          You can still match them by hand.
        </p>
      </DecisionDialog>
    );
  }
  if (action === "unmatch") {
    const texts = {
      APPROVED:
        "The approved match is removed. The invoice and the payment are unmatched again, and matching may suggest them again.",
      AUTO_MATCHED:
        "The invoice and the payment become unmatched, and matching does not pair them again. You can still match them by hand.",
      REJECTED:
        "The rejection is taken back. Matching may suggest this pair again the next time it runs.",
      SUGGESTED: "",
    };
    const undo = match.status === "REJECTED";
    return (
      <DecisionDialog
        {...shared}
        title={undo ? "Undo this rejection?" : "Unmatch?"}
        confirmLabel={undo ? "Undo rejection" : "Unmatch"}
        danger={!undo}
        noteRequired={false}
        withNote={false}
      >
        <p>{texts[match.status]}</p>
      </DecisionDialog>
    );
  }
  return (
    <DecisionDialog
      {...shared}
      title="Approve this match?"
      confirmLabel="Approve"
      noteLabel={justify ? "Justification" : "Note"}
      noteRequired={justify}
      noteHint={
        justify ? "For example “bank fee of 2.50 deducted by the sender’s bank”." : undefined
      }
    >
      {justify ? (
        <>
          <p className="font-medium">This match does not pass every rule:</p>
          <BrokenRules rules={brokenRules(match, decide.error)} />
          <p>
            Approve it only if you know why it is still right. Your justification is kept with the
            match, and a difference in amounts is recorded as an accepted exception.
          </p>
        </>
      ) : (
        <p>
          {match.status === "AUTO_MATCHED"
            ? "You confirm the automatic match. Running matching again will not change it."
            : "The invoice is recorded as paid by this payment. Running matching again will not change your decision."}
        </p>
      )}
    </DecisionDialog>
  );
}
