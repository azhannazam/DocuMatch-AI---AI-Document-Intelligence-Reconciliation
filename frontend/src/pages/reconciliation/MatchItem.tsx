import { ChevronDown, Search } from "lucide-react";
import { useId, useState, type MouseEvent } from "react";
import { useNavigate } from "react-router";
import { useMatch } from "../../api/review";
import type { Match } from "../../api/types";
import { Button } from "../../components/Button";
import { cx } from "../../components/cx";
import { MatchDetails } from "../../components/MatchDetails";
import { Money } from "../../components/Money";
import { MatchStatusChip } from "../../components/StatusChip";
import { formatAmount, formatDate, plural } from "../../lib/format";
import { fromMinor } from "../../lib/money";
import { ruleName } from "../../lib/reviewLabels";
import { CandidateList } from "../../components/CandidateList";
import type { MatchAction } from "./MatchDialogs";

type MatchItemProps = {
  match: Match;
  /** Approve, Reject and Unmatch are offered. */
  canDecide: boolean;
  onAction: (match: Match, action: MatchAction, opener: HTMLElement) => void;
  initiallyOpen?: boolean;
};

function invoiceTitle(match: Match): string {
  const [first] = match.invoices;
  if (!first) return "No invoice";
  const supplier = first.supplier_name ?? "Unknown supplier";
  if (match.invoices.length > 1) return `${match.invoices.length} invoices · ${supplier}`;
  return `${first.invoice_number ?? "No number"} · ${supplier}`;
}

function paymentTitle(match: Match): string {
  const [first] = match.transactions;
  if (!first) return "No payment";
  return match.transactions.length > 1
    ? `${match.transactions.length} payments`
    : first.description;
}

const sum = (values: number[]) => values.reduce((total, value) => total + value, 0);

/** Why a person is needed, in a few words: the rules that failed. */
export function attentionReason(match: Match): string | null {
  if (match.status !== "SUGGESTED") return null;
  const failed = match.rule_checks.filter((check) => !check.passed);
  const gates = failed.filter((check) => check.is_gate);
  const shown = (gates.length > 0 ? gates : failed).map((check) => ruleName(check.rule));
  if (shown.length === 0) return null;
  // The rule names say what should hold ("Score high enough"), so they are listed as not met.
  return `${gates.length > 0 ? "Does not fit" : "Needs a person"}, not met: ${shown.join(", ").toLowerCase()}`;
}

export function MatchItem({ match, canDecide, onAction, initiallyOpen = false }: MatchItemProps) {
  const [open, setOpen] = useState(initiallyOpen);
  const id = useId();
  const navigate = useNavigate();
  const titleId = `${id}-title`;
  const [invoice] = match.invoices;
  const [payment] = match.transactions;
  const paid = sum(match.transactions.map((row) => row.allocated_here_minor));
  const reason = attentionReason(match);
  const action = (kind: MatchAction) => ({
    "aria-describedby": titleId,
    onClick: (event: MouseEvent<HTMLButtonElement>) => onAction(match, kind, event.currentTarget),
  });

  return (
    <li data-review-item className="rounded-lg border border-line bg-surface">
      <div className="grid gap-x-5 gap-y-2 px-4 pt-3 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto]">
        <div className="min-w-0">
          <p className="text-sm text-muted">{match.invoices.length > 1 ? "Invoices" : "Invoice"}</p>
          <h3 id={titleId} className="font-semibold wrap-anywhere">
            {invoiceTitle(match)}
          </h3>
          <p className="text-sm text-muted">
            {invoice?.invoice_date ? formatDate(invoice.invoice_date) : "No date"} · total{" "}
            {formatAmount(fromMinor(sum(match.invoices.map((row) => row.total_minor ?? 0))))}
          </p>
        </div>
        <div className="min-w-0">
          <p className="text-sm text-muted">
            {match.transactions.length > 1 ? "Payments" : "Payment"}
          </p>
          <p className="font-medium wrap-anywhere">{paymentTitle(match)}</p>
          <p className="text-sm text-muted">
            {payment ? formatDate(payment.txn_date) : ""}
            {match.receipts.length > 0 && ` · ${plural(match.receipts.length, "receipt")}`}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 md:flex-col md:items-end">
          <span className="font-semibold">
            <Money value={fromMinor(paid)} currency={payment?.currency} />
          </span>
          <MatchStatusChip status={match.status} />
          {match.score !== null && (
            <span className="text-sm text-muted">Score {Math.round(match.score)}</span>
          )}
        </div>
      </div>
      {(reason || match.difference_minor !== 0) && (
        <p className="px-4 pt-1 text-sm text-warn">
          {reason}
          {reason && match.difference_minor !== 0 && " · "}
          {match.difference_minor !== 0 &&
            `Difference ${formatAmount(match.difference.replace(/^-/, ""))}`}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2 px-2.5 py-2 max-md:flex-col max-md:items-stretch">
        <button
          type="button"
          data-review-focus
          aria-expanded={open}
          aria-controls={`${id}-details`}
          onClick={() => setOpen(!open)}
          className="inline-flex min-h-9 items-center gap-1.5 rounded-md px-1.5 text-accent hover:bg-sunken max-md:min-h-11"
        >
          <ChevronDown
            aria-hidden
            className={cx("size-4 transition-transform", open && "rotate-180")}
          />
          {open ? "Hide details" : "Show details"}
          <span className="sr-only">: {invoiceTitle(match)}</span>
        </button>
        {canDecide && (
          <div className="flex flex-wrap gap-2 max-md:*:flex-1 md:ml-auto">
            {match.status === "SUGGESTED" && (
              <>
                <Button data-shortcut="r" {...action("reject")}>
                  Reject
                </Button>
                <Button variant="primary" data-shortcut="a" {...action("approve")}>
                  Approve
                </Button>
              </>
            )}
            {match.status === "AUTO_MATCHED" && (
              <>
                <Button {...action("unmatch")}>Unmatch</Button>
                <Button data-shortcut="a" {...action("approve")}>
                  Approve
                </Button>
              </>
            )}
            {match.status === "APPROVED" && <Button {...action("unmatch")}>Unmatch</Button>}
            {match.status === "REJECTED" && <Button {...action("unmatch")}>Undo rejection</Button>}
          </div>
        )}
      </div>
      <div id={`${id}-details`} hidden={!open} className="border-t border-line px-4 py-3">
        {open && (
          <div className="flex flex-col gap-4">
            <MatchDetails match={match} />
            {match.status === "SUGGESTED" && invoice && <OtherCandidates match={match} />}
            {canDecide && match.status === "SUGGESTED" && invoice && (
              <Button
                className="self-start"
                onClick={() =>
                  void navigate(`/batches/${match.batch_id}/match/new?invoice=${invoice.id}`)
                }
              >
                <Search aria-hidden className="size-4" />
                Find match
              </Button>
            )}
          </div>
        )}
      </div>
    </li>
  );
}

/** Other payments that could fit the first invoice, from the match's detail. */
function OtherCandidates({ match }: { match: Match }) {
  const { data } = useMatch(match.id);
  const ids = new Set(match.transactions.map((row) => row.id));
  const others = data?.candidates.filter((candidate) => !ids.has(candidate.transaction.id)) ?? [];
  if (others.length === 0) return null;
  return (
    <section aria-label="Other payments that could fit" className="flex flex-col gap-2">
      <h4 className="font-semibold">Other payments that could fit</h4>
      <CandidateList candidates={others.slice(0, 3)} />
    </section>
  );
}
