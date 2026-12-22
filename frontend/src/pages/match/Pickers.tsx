import type { ReactNode } from "react";
import { useCallback, useState } from "react";
import { errorMessage } from "../../api/client";
import { useBatchData } from "../../api/hooks";
import type { BatchTransaction, InvoiceRow, ReceiptRow } from "../../api/types";
import { Button } from "../../components/Button";
import { cx } from "../../components/cx";
import { ErrorBanner } from "../../components/ErrorBanner";
import { SearchField } from "../../components/FilterBar";
import { Loading } from "../../components/Loading";
import { Money } from "../../components/Money";
import { ReconciliationChip } from "../../components/StatusChip";
import { formatDate } from "../../lib/format";
import { fromMinor } from "../../lib/money";
import { invoiceLeft, paymentLeft } from "./allocation";

const PICK_SIZE = 10;

type Query<T> = {
  data: { items: T[]; total: number } | undefined;
  error: Error | null;
  refetch: () => unknown;
};

function Results<T>(props: { query: Query<T>; what: string; children: (rows: T[]) => ReactNode }) {
  const { query, what, children } = props;
  if (query.error) {
    return <ErrorBanner message={errorMessage(query.error)} onRetry={() => void query.refetch()} />;
  }
  if (!query.data) return <Loading label={`Loading ${what}…`} />;
  if (query.data.items.length === 0) return <p className="py-2 text-muted">No {what} found.</p>;
  return (
    <>
      {children(query.data.items)}
      {query.data.total > query.data.items.length && (
        <p className="text-sm text-muted">
          Showing {query.data.items.length} of {query.data.total}. Search to find others.
        </p>
      )}
    </>
  );
}

function useSearch() {
  const [q, setQ] = useState("");
  return { q, onSearch: useCallback((value: string) => setQ(value), []) };
}

type InvoicePickerProps = {
  batchId: number;
  chosen: number[];
  onChoose: (invoice: InvoiceRow) => void;
  blocked: (invoice: InvoiceRow) => string | null;
};

/** Invoices that still need a payment. */
export function InvoicePicker({ batchId, chosen, onChoose, blocked }: InvoicePickerProps) {
  const { q, onSearch } = useSearch();
  const query = useBatchData(batchId, "invoices", {
    page: 1,
    page_size: PICK_SIZE,
    q,
    reconciliation_status: ["UNMATCHED", "SUGGESTED", "PARTIALLY_MATCHED"],
  });
  return (
    <div className="flex flex-col gap-2">
      <SearchField label="Find an invoice by number or supplier" value={q} onSearch={onSearch} />
      <Results query={query} what="open invoices">
        {(rows) => (
          <ul className="flex flex-col gap-2">
            {rows
              .filter((invoice) => !chosen.includes(invoice.id))
              .map((invoice) => {
                const reason = blocked(invoice);
                const name = `${invoice.invoice_number ?? "No number"} · ${invoice.supplier_name ?? "Unknown supplier"}`;
                return (
                  <li
                    key={invoice.id}
                    className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-md border border-line bg-surface px-3 py-2.5"
                  >
                    <span className="flex min-w-0 flex-1 basis-56 flex-col">
                      <span className="font-medium wrap-anywhere">{name}</span>
                      <span className="text-sm text-muted">
                        {invoice.invoice_date ? formatDate(invoice.invoice_date) : "No date"} · owes{" "}
                        <Money
                          value={fromMinor(invoiceLeft(invoice))}
                          currency={invoice.currency}
                        />
                      </span>
                      {reason && <span className="text-sm text-muted">{reason}</span>}
                    </span>
                    <ReconciliationChip status={invoice.reconciliation_status} />
                    <Button
                      disabled={reason !== null}
                      aria-label={`Choose ${name}`}
                      onClick={() => onChoose(invoice)}
                      className="max-sm:w-full"
                    >
                      Choose
                    </Button>
                  </li>
                );
              })}
          </ul>
        )}
      </Results>
    </div>
  );
}

type CheckListProps<T> = {
  rows: T[];
  chosen: ReadonlySet<number>;
  onToggle: (row: T) => void;
  blocked: (row: T) => string | null;
  render: (row: T) => { name: string; detail: ReactNode; amount: ReactNode };
};

function CheckList<T extends { id: number }>(props: CheckListProps<T>) {
  const { rows, chosen, onToggle, blocked, render } = props;
  return (
    <ul className="flex flex-col gap-2">
      {rows.map((row) => {
        const { name, detail, amount } = render(row);
        const isChosen = chosen.has(row.id);
        const reason = isChosen ? null : blocked(row);
        return (
          <li key={row.id}>
            <label
              className={cx(
                "flex items-start gap-3 rounded-md border px-3 py-2.5",
                isChosen ? "border-accent bg-accent-soft" : "border-line bg-surface",
                reason ? "cursor-not-allowed opacity-70" : "cursor-pointer hover:bg-canvas",
              )}
            >
              <input
                type="checkbox"
                checked={isChosen}
                disabled={reason !== null}
                aria-label={name}
                onChange={() => onToggle(row)}
                className="mt-1 size-4.5 shrink-0 accent-accent"
              />
              <span className="flex min-w-0 flex-1 flex-col">
                <span className="font-medium wrap-anywhere">{name}</span>
                <span className="text-sm text-muted">{detail}</span>
                {reason && <span className="text-sm text-muted">{reason}</span>}
              </span>
              <span className="shrink-0">{amount}</span>
            </label>
          </li>
        );
      })}
    </ul>
  );
}

type PaymentPickerProps = {
  batchId: number;
  chosen: ReadonlySet<number>;
  onToggle: (payment: BatchTransaction) => void;
  blocked: (payment: BatchTransaction) => string | null;
};

/** Money going out that is not fully matched yet. */
export function PaymentPicker({ batchId, chosen, onToggle, blocked }: PaymentPickerProps) {
  const { q, onSearch } = useSearch();
  const query = useBatchData(batchId, "transactions", {
    page: 1,
    page_size: PICK_SIZE,
    q,
    direction: "DEBIT",
    reconciliation_status: ["UNMATCHED", "SUGGESTED", "PARTIALLY_MATCHED"],
  });
  return (
    <div className="flex flex-col gap-2">
      <SearchField
        label="Find a payment by description or reference"
        value={q}
        onSearch={onSearch}
      />
      <Results query={query} what="open payments">
        {(rows) => (
          <CheckList
            rows={rows}
            chosen={chosen}
            onToggle={onToggle}
            blocked={blocked}
            render={(payment) => ({
              name: `Use payment ${payment.description}`,
              detail: `${formatDate(payment.txn_date)}${payment.reference ? ` · ${payment.reference}` : ""}`,
              amount: <Money value={fromMinor(paymentLeft(payment))} currency={payment.currency} />,
            })}
          />
        )}
      </Results>
    </div>
  );
}

type ReceiptPickerProps = {
  batchId: number;
  chosen: ReadonlySet<number>;
  onToggle: (receipt: ReceiptRow) => void;
};

/** Receipts are evidence: they never pay an invoice by themselves. */
export function ReceiptPicker({ batchId, chosen, onToggle }: ReceiptPickerProps) {
  const { q, onSearch } = useSearch();
  const query = useBatchData(batchId, "receipts", {
    page: 1,
    page_size: PICK_SIZE,
    q,
    reconciliation_status: ["UNMATCHED", "SUGGESTED"],
  });
  return (
    <div className="flex flex-col gap-2">
      <SearchField label="Find a receipt by number or payee" value={q} onSearch={onSearch} />
      <Results query={query} what="receipts">
        {(rows) => (
          <CheckList
            rows={rows}
            chosen={chosen}
            onToggle={onToggle}
            blocked={() => null}
            render={(receipt) => ({
              name: `Add receipt ${receipt.receipt_number ?? "without number"} · ${receipt.payee_name ?? "unknown payee"}`,
              detail: receipt.payment_date ? formatDate(receipt.payment_date) : "No date",
              amount: <Money value={receipt.amount} currency={receipt.currency} />,
            })}
          />
        )}
      </Results>
    </div>
  );
}
