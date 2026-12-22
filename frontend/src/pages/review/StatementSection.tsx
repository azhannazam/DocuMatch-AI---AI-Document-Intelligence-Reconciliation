import { BetweenHorizontalStart, Pencil, Plus, Trash2 } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import { errorMessage } from "../../api/client";
import { PAGE_SIZE, useDocumentTransactions } from "../../api/hooks";
import type { DocumentDetail, ImportReport, Transaction } from "../../api/types";
import { Button } from "../../components/Button";
import { cx } from "../../components/cx";
import { DataTable, type Column } from "../../components/DataTable";
import { EmptyState } from "../../components/EmptyState";
import { ErrorBanner } from "../../components/ErrorBanner";
import { Loading } from "../../components/Loading";
import { DirectedMoney, Money } from "../../components/Money";
import { Pagination } from "../../components/Pagination";
import { RowAction } from "../../components/RowAction";
import { formatDate, plural } from "../../lib/format";
import { direction } from "../../lib/labels";
import { AiTag } from "../../components/AiTag";
import { DeleteTransactionDialog, TransactionDialog } from "./TransactionDialog";

/** Amounts are never converted, so one in another currency than the batch's has to stand out. */
function ForeignCurrency({ code }: { code: string }) {
  return (
    <span
      title="Not the currency of this batch"
      className="ml-1.5 inline-block rounded-sm border border-warn bg-warn-soft px-1 text-xs font-semibold text-warn"
    >
      {code}
    </span>
  );
}

function columnsFor(batchCurrency: string): Column<Transaction>[] {
  const foreign = (row: Transaction) =>
    row.currency !== batchCurrency && <ForeignCurrency code={row.currency} />;
  return [
    {
      header: "Date",
      cell: (row) => <span className="whitespace-nowrap">{formatDate(row.txn_date)}</span>,
    },
    {
      header: "Description",
      card: "title",
      cell: (row) => (
        <span className="wrap-anywhere">
          {row.description}
          {row.was_corrected && <span className="text-sm text-muted"> (by hand)</span>}
          {row.reference && (
            <span className="block text-sm font-normal text-muted">{row.reference}</span>
          )}
        </span>
      ),
    },
    {
      header: "Amount",
      align: "right",
      cell: (row) => (
        <>
          <span className="whitespace-nowrap">
            <DirectedMoney value={row.amount} direction={row.direction} />
            {foreign(row)}
          </span>
          <span className="block text-sm text-muted">{direction[row.direction]}</span>
        </>
      ),
    },
    {
      header: "Balance",
      align: "right",
      hideBelow: "xl",
      cell: (row) => (
        <span className="whitespace-nowrap">
          <Money value={row.balance} />
          {row.balance !== null && foreign(row)}
        </span>
      ),
    },
  ];
}

/**
 * The currency the server gives a new row: the one all rows share, else the batch's. Null when that
 * depends on rows that are not loaded.
 */
function currencyOfNewRow(rows: Transaction[], total: number, batchCurrency: string) {
  const [first, ...others] = new Set(rows.map((row) => row.currency));
  if (first === undefined || first === batchCurrency || others.length > 0) return batchCurrency;
  return rows.length === total ? first : null;
}

const lastPage = (document: DocumentDetail) =>
  Math.max(1, Math.ceil(document.transaction_count / PAGE_SIZE));

type OpenDialog =
  { kind: "edit" | "delete"; row: Transaction } | { kind: "add"; before?: Transaction } | null;

type StatementSectionProps = {
  document: DocumentDetail;
  canChange: boolean;
  /** After a transaction was added, corrected or deleted. */
  onChanged: () => void;
};

/** The transactions of a bank statement or listing, and what happened when they were imported. */
export function StatementSection({ document, canChange, onChanged }: StatementSectionProps) {
  const [chosenPage, setPage] = useState(1);
  const [dialog, setDialog] = useState<OpenDialog>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  // The last page disappears when its only row is deleted.
  const page = Math.min(chosenPage, lastPage(document));
  const { data, error, refetch, isPlaceholderData } = useDocumentTransactions(document.id, page);
  const batchCurrency = document.batch.currency;
  const columns = useMemo(() => columnsFor(batchCurrency), [batchCurrency]);
  const rows = data?.items ?? [];
  // A failed attempt to read the file leaves an extraction as well, but no report.
  const readByAi = document.extraction !== null && document.import_report !== null;
  const isSpreadsheet = document.pages.length === 0;
  const close = () => setDialog(null);
  const latestOf = (row: Transaction) => rows.find(({ id }) => id === row.id);

  const rowActions = (row: Transaction) => {
    const subject = `${row.description}, line ${row.line_no}`;
    return (
      <div
        className={cx(
          "flex flex-wrap justify-end gap-1 md:flex-nowrap md:gap-0",
          // Beside a page image, a small screen has no width left for three buttons in a row.
          !isSpreadsheet && "lg:max-xl:flex-col",
        )}
      >
        <RowAction
          icon={Pencil}
          label="Edit"
          subject={subject}
          onClick={() => setDialog({ kind: "edit", row })}
        />
        <RowAction
          icon={BetweenHorizontalStart}
          label="Add a row above"
          subject={subject}
          onClick={() => setDialog({ kind: "add", before: row })}
        />
        <RowAction
          icon={Trash2}
          label="Delete"
          subject={subject}
          onClick={() => setDialog({ kind: "delete", row })}
        />
      </div>
    );
  };

  return (
    <section aria-labelledby="transactions" className="flex min-w-0 flex-col gap-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2
          id="transactions"
          ref={headingRef}
          tabIndex={-1}
          className="text-lg font-semibold outline-none"
        >
          {plural(document.transaction_count, "transaction")}
        </h2>
        <p className="text-sm text-muted">
          Amounts in {batchCurrency}
          {rows.some((row) => row.currency !== batchCurrency) && ", unless marked otherwise"}
        </p>
      </div>
      {readByAi && (
        <p className="flex items-center gap-2 text-sm text-muted">
          <AiTag /> The AI model put these rows together. Compare them with the page.
        </p>
      )}
      {document.import_report && (
        <ReportNote
          report={document.import_report}
          mappingLink={isSpreadsheet ? `/documents/${document.id}/mapping` : null}
        />
      )}
      {error && <ErrorBanner message={errorMessage(error)} onRetry={() => void refetch()} />}
      {!data && !error && <Loading label="Loading transactions…" />}
      {data?.items.length === 0 && (
        <EmptyState title="No transactions">
          {document.import_report && "No row of this document could be read as a transaction. "}
          {canChange && "Add the transactions by hand, one after the other."}
        </EmptyState>
      )}
      {rows.length > 0 && (
        <DataTable
          caption="Transactions"
          columns={columns}
          rows={rows}
          rowKey={(row) => row.id}
          stale={isPlaceholderData}
          actions={canChange ? rowActions : undefined}
        />
      )}
      {canChange && data && (
        <Button className="self-start" onClick={() => setDialog({ kind: "add" })}>
          <Plus aria-hidden className="size-4" />
          Add transaction
        </Button>
      )}
      {data && <Pagination page={page} pageSize={PAGE_SIZE} total={data.total} onPage={setPage} />}

      {dialog?.kind === "edit" && (
        <TransactionDialog
          document={document}
          row={dialog.row}
          latest={latestOf(dialog.row)}
          currency={dialog.row.currency}
          onSaved={onChanged}
          onClose={close}
        />
      )}
      {dialog?.kind === "add" && (
        <TransactionDialog
          document={document}
          row={null}
          before={dialog.before}
          currency={currencyOfNewRow(rows, data?.total ?? 0, batchCurrency)}
          onSaved={(detail) => {
            onChanged();
            // A row at the end is shown, wherever the user was.
            if (!dialog.before) setPage(lastPage(detail));
          }}
          onClose={close}
        />
      )}
      {dialog?.kind === "delete" && (
        <DeleteTransactionDialog
          document={document}
          row={latestOf(dialog.row) ?? dialog.row}
          onDeleted={() => {
            onChanged();
            close();
            // The button that opened the dialog goes away with its row.
            requestAnimationFrame(() => headingRef.current?.focus());
          }}
          onClose={close}
        />
      )}
    </section>
  );
}

const SHORT_LIST = 5;

function ReportNote({ report, mappingLink }: { report: ImportReport; mappingLink: string | null }) {
  const { imported, skipped } = report;
  const rows = (
    <ul className="flex flex-col gap-0.5 text-sm">
      {skipped.map(({ row, reason }) => (
        <li key={row} className="wrap-anywhere">
          Row {row}: {reason}
        </li>
      ))}
    </ul>
  );
  return (
    <div className="flex flex-col gap-2 rounded-md border border-line bg-surface px-3.5 py-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <p>
          <span className="font-semibold">{plural(imported, "row")} imported</span>
          {skipped.length > 0 ? `, ${skipped.length} skipped` : ", none skipped"}
        </p>
        {mappingLink && (
          <Link to={mappingLink} className="text-accent underline underline-offset-2 max-md:py-2.5">
            Match columns
          </Link>
        )}
      </div>
      {skipped.length > 0 && skipped.length <= SHORT_LIST && rows}
      {skipped.length > SHORT_LIST && (
        <details>
          <summary className="flex min-h-9 cursor-pointer items-center text-accent max-md:min-h-11">
            Show skipped rows
          </summary>
          <div className="max-h-72 overflow-y-auto">{rows}</div>
        </details>
      )}
    </div>
  );
}
