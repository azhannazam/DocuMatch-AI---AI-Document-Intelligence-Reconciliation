import type { Match } from "../api/types";
import { formatAmount, formatDateTime } from "../lib/format";
import { AiNote } from "./AiTag";
import { InvoiceCard, PaymentCard, ReceiptCard } from "./Records";
import { RuleCheckList } from "./RuleCheckList";
import { ScoreDetails } from "./ScoreDetails";

/** Both sides of a match, why the rules decided as they did, and who decided what. */
export function MatchDetails({ match }: { match: Match }) {
  const several = match.invoices.length > 1 || match.transactions.length > 1;
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <div className="grid gap-3 md:grid-cols-2">
        <div className="flex min-w-0 flex-col gap-2">
          {match.invoices.map((invoice) => (
            <InvoiceCard
              key={invoice.id}
              invoice={invoice}
              allocated={several ? invoice.allocated_here : undefined}
            />
          ))}
        </div>
        <div className="flex min-w-0 flex-col gap-2">
          {match.transactions.map((payment) => (
            <PaymentCard
              key={payment.id}
              payment={payment}
              allocated={several ? payment.allocated_here : undefined}
            />
          ))}
          {match.receipts.map((receipt) => (
            <ReceiptCard key={receipt.id} receipt={receipt} />
          ))}
        </div>
      </div>
      <Difference match={match} />
      <div className="grid gap-4 md:grid-cols-2">
        {match.rule_checks.length > 0 && <RuleCheckList checks={match.rule_checks} />}
        {match.score_breakdown && <ScoreDetails score={match.score_breakdown} />}
      </div>
      {match.ai_rationale && <AiNote title="AI explanation">{match.ai_rationale}</AiNote>}
      <Decision match={match} />
    </div>
  );
}

function Difference({ match }: { match: Match }) {
  if (match.difference_minor === 0) return null;
  const amount = formatAmount(match.difference.replace(/^-/, ""));
  const paid = match.transactions.length > 1 ? "The payments are" : "The payment is";
  const owed = match.invoices.length > 1 ? "the invoices owe" : "the invoice owes";
  const side = match.difference_minor < 0 ? "less" : "more";
  return (
    <p className="rounded-md bg-warn-soft px-3 py-2 text-warn">
      {paid} {amount} {side} than {owed}.
    </p>
  );
}

function Decision({ match }: { match: Match }) {
  const by = match.decided_by?.display_name;
  const when = match.decided_at ? formatDateTime(match.decided_at) : null;
  if (!by && !match.decision_note && match.origin !== "MANUAL") return null;
  const what =
    match.origin === "MANUAL"
      ? "Matched by hand"
      : match.status === "REJECTED"
        ? "Rejected"
        : "Approved";
  return (
    <div className="border-t border-line pt-3 text-sm">
      <p>
        <span className="font-medium">{what}</span>
        {by && ` by ${by}`}
        {when && `, ${when}`}
      </p>
      {match.decision_note && (
        <p className="mt-0.5 wrap-anywhere whitespace-pre-line text-muted">
          “{match.decision_note}”
        </p>
      )}
    </div>
  );
}
