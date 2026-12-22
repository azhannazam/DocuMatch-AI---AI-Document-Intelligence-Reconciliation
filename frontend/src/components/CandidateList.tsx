import type { Candidate } from "../api/types";
import { formatDate, formatScore } from "../lib/format";
import { ruleMiss, ruleName } from "../lib/reviewLabels";
import { cx } from "./cx";
import { Money } from "./Money";

type CandidateListProps = {
  candidates: Candidate[];
  /** With these, each candidate can be chosen. */
  selected?: ReadonlySet<number>;
  onToggle?: (candidate: Candidate) => void;
  disabled?: (candidate: Candidate) => string | null;
};

/** The reasons for a candidate in a few words: what fits, and what does not. */
export function candidateReasons(candidate: Candidate): { fits: string[]; misses: string[] } {
  const gates = candidate.checks.filter((check) => check.is_gate);
  return {
    fits: gates.filter((check) => check.passed).map((check) => ruleName(check.rule)),
    misses: gates.filter((check) => !check.passed).map((check) => ruleMiss(check.rule)),
  };
}

/** Payments that could pay an invoice, best first, with the reasons. */
export function CandidateList({ candidates, selected, onToggle, disabled }: CandidateListProps) {
  return (
    <ul className="flex flex-col gap-2">
      {candidates.map((candidate) => {
        const { transaction: payment } = candidate;
        const { fits, misses } = candidateReasons(candidate);
        const chosen = selected?.has(payment.id) ?? false;
        const blocked = disabled?.(candidate) ?? null;
        const body = (
          <>
            <span className="flex min-w-0 flex-1 flex-col gap-0.5">
              <span className="font-medium wrap-anywhere">{payment.description}</span>
              <span className="text-sm text-muted">
                {formatDate(payment.txn_date)}
                {payment.reference && ` · ${payment.reference}`}
                {candidate.remaining_minor !== payment.amount_minor &&
                  ` · ${candidate.remaining} left of ${payment.amount}`}
              </span>
              {fits.length > 0 && <span className="text-sm">Fits: {fits.join(", ")}</span>}
              {misses.length > 0 && (
                <span className="text-sm text-bad">Does not fit: {misses.join(", ")}</span>
              )}
              {candidate.was_rejected && (
                <span className="text-sm text-warn">Someone rejected this pair before.</span>
              )}
              {blocked && <span className="text-sm text-muted">{blocked}</span>}
            </span>
            <span className="flex shrink-0 flex-col items-end gap-0.5">
              <Money value={candidate.remaining} currency={payment.currency} />
              <span className="text-sm text-muted">Score {formatScore(candidate.score.total)}</span>
            </span>
          </>
        );
        return (
          <li key={payment.id}>
            {onToggle ? (
              <label
                className={cx(
                  "flex cursor-pointer items-start gap-3 rounded-md border px-3 py-2.5",
                  chosen
                    ? "border-accent bg-accent-soft"
                    : "border-line bg-surface hover:bg-canvas",
                  blocked && "cursor-not-allowed opacity-70",
                )}
              >
                <input
                  type="checkbox"
                  checked={chosen}
                  disabled={blocked !== null && !chosen}
                  onChange={() => onToggle(candidate)}
                  aria-label={`Use payment ${payment.description}, ${candidate.remaining} ${payment.currency}, ${formatDate(payment.txn_date)}`}
                  className="mt-1 size-4.5 shrink-0 accent-accent"
                />
                {body}
              </label>
            ) : (
              <div className="flex items-start gap-3 rounded-md border border-line bg-canvas px-3 py-2.5">
                {body}
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}
