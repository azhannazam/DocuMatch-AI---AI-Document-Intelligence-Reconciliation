import type { ReactNode } from "react";
import { Link } from "react-router";
import type { BatchDetail, BatchSummary } from "../../api/types";
import { Money } from "../../components/Money";
import { formatAmount, plural } from "../../lib/format";
import { hasResults } from "../../lib/matchingState";
import { fromMinor } from "../../lib/money";
import { severities, severity } from "../../lib/reviewLabels";

type TileProps = { label: string; to: string; value: ReactNode; note: ReactNode };

function Tile({ label, to, value, note }: TileProps) {
  return (
    <li className="min-w-0">
      <Link
        to={to}
        className="flex h-full min-h-11 flex-col gap-0.5 rounded-lg border border-line bg-surface px-4 py-3 hover:border-line-strong"
      >
        <span className="text-sm text-muted">{label}</span>
        <span className="text-lg font-semibold wrap-anywhere">{value}</span>
        <span className="text-sm text-muted">{note}</span>
      </Link>
    </li>
  );
}

/** The figures that matter most. Before matching has run they say what to do, not "0". */
export function SummaryTiles({ batch, summary }: { batch: BatchDetail; summary: BatchSummary }) {
  const base = `/batches/${batch.id}`;
  const { documents, invoices, exceptions } = summary;
  const matched = hasResults(summary);
  const bySeverity = severities
    .filter((key) => (exceptions.by_severity[key] ?? 0) > 0)
    .map((key) => `${exceptions.by_severity[key]} ${severity[key].text.toLowerCase()}`)
    .join(", ");

  return (
    <ul aria-label="Summary" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      <Tile
        label="Documents"
        to={`${base}/documents`}
        value={documents.total}
        note={
          documents.in_progress > 0
            ? `${documents.in_progress} still being read`
            : documents.failed > 0
              ? `${documents.failed} could not be read`
              : "All read"
        }
      />
      <Tile
        label="Reconciled value"
        to={`${base}/reconciliation`}
        value={
          invoices.total === 0 ? (
            "No invoices yet"
          ) : matched ? (
            <>
              <Money value={fromMinor(invoices.reconciled_minor)} />{" "}
              <span className="text-base font-normal text-muted">
                of {formatAmount(fromMinor(invoices.total_minor))} {batch.currency}
              </span>
            </>
          ) : (
            "Not matched yet"
          )
        }
        note={
          matched && invoices.total > 0
            ? `${invoices.reconciled} of ${plural(invoices.total, "invoice")} paid in full`
            : invoices.total > 0
              ? "Run matching to find out"
              : "Upload invoices to start"
        }
      />
      <Tile
        label="Open exceptions"
        to={`${base}/exceptions`}
        value={matched || exceptions.open > 0 ? exceptions.open : "Not checked yet"}
        note={
          exceptions.open > 0
            ? `${bySeverity} priority`
            : matched
              ? "Nothing waiting"
              : "Checked when matching runs"
        }
      />
      <Tile
        label="Needs review"
        to={`${base}/documents?status=NEEDS_REVIEW`}
        value={documents.needs_review}
        note={documents.needs_review > 0 ? "documents to check" : "Nothing to check"}
      />
    </ul>
  );
}
