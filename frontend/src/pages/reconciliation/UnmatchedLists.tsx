import { Search } from "lucide-react";
import { useNavigate } from "react-router";
import { useBatchData } from "../../api/hooks";
import type { BatchDetail, BatchTransaction, InvoiceRow } from "../../api/types";
import { Button } from "../../components/Button";
import { ConfidenceBadge } from "../../components/ConfidenceBadge";
import { DataTable, type Column } from "../../components/DataTable";
import { Money } from "../../components/Money";
import { QueryList } from "../../components/QueryList";
import { DocumentLink } from "../../components/Records";
import { ReconciliationChip } from "../../components/StatusChip";
import { usePermissions } from "../../components/userContext";
import { useListParams } from "../../hooks/useListParams";
import { formatDate } from "../../lib/format";
import { reconciliationStatus } from "../../lib/reviewLabels";
import { openStatuses, readFilters, type ListFilters } from "./filters";
import { ListFilterBar } from "./ListFilterBar";

const statusOptions = openStatuses.map((value) => ({
  value,
  text: reconciliationStatus[value].text,
}));
/** Invoices and transactions take the same filters as matches, without the score. */
function rowQuery(filters: ListFilters) {
  const { q, amount_min, amount_max, date_from, date_to } = filters;
  const chosen = openStatuses.find((status) => status === filters.status);
  return {
    q,
    amount_min,
    amount_max,
    date_from,
    date_to,
    reconciliation_status: chosen ? [chosen] : openStatuses,
  };
}

const date = (value: string | null) => (
  <span className="whitespace-nowrap">{value ? formatDate(value) : "–"}</span>
);

const invoiceColumns: Column<InvoiceRow>[] = [
  {
    header: "Invoice",
    card: "title",
    cell: (row) => (
      <DocumentLink id={row.document_id}>{row.invoice_number ?? "No number"}</DocumentLink>
    ),
  },
  {
    header: "Supplier",
    cell: (row) => <span className="wrap-anywhere">{row.supplier_name ?? "–"}</span>,
  },
  { header: "Date", cell: (row) => date(row.invoice_date) },
  { header: "Due", hideBelow: "lg", cell: (row) => date(row.due_date) },
  {
    header: "Still owed",
    align: "right",
    cell: (row) => <Money value={row.outstanding ?? row.total} currency={row.currency} />,
  },
  {
    header: "Status",
    card: "corner",
    cell: (row) => <ReconciliationChip status={row.reconciliation_status} />,
  },
  {
    header: "Reading",
    hideBelow: "xl",
    cell: (row) => <ConfidenceBadge value={row.confidence} empty="–" />,
  },
];

const paymentColumns: Column<BatchTransaction>[] = [
  { header: "Date", cell: (row) => date(row.txn_date) },
  {
    header: "Payment",
    card: "title",
    cell: (row) => (
      <span className="wrap-anywhere">
        <DocumentLink id={row.document_id}>{row.description}</DocumentLink>
        {(row.counterparty_name || row.reference) && (
          <span className="block text-sm font-normal text-muted">
            {[row.counterparty_name, row.reference].filter(Boolean).join(" · ")}
          </span>
        )}
      </span>
    ),
  },
  {
    header: "Amount",
    align: "right",
    cell: (row) => <Money value={row.amount} currency={row.currency} />,
  },
  {
    header: "Status",
    card: "corner",
    cell: (row) => <ReconciliationChip status={row.reconciliation_status} />,
  },
  {
    header: "Source",
    hideBelow: "xl",
    cell: (row) => <span className="wrap-anywhere text-muted">{row.filename}</span>,
  },
];

export function UnmatchedInvoices({ batch }: { batch: BatchDetail }) {
  const can = usePermissions().batch(batch);
  const navigate = useNavigate();
  const { params, page, setPage } = useListParams();
  const { filters, count, extra } = readFilters(params, openStatuses);
  const query = useBatchData(batch.id, "invoices", {
    page,
    ...rowQuery(filters),
  });
  return (
    <>
      <ListFilterBar
        filters={filters}
        extra={extra}
        searchLabel="Search by invoice number or supplier"
        dateLabel="Invoice date"
        statuses={statusOptions}
      />
      <QueryList
        what="unmatched invoices"
        emptyTitle="No unmatched invoices"
        query={query}
        page={page}
        onPage={setPage}
        filtered={count > 0}
        empty="Every invoice is matched or waiting for approval."
      >
        {(rows, stale) => (
          <DataTable
            caption="Unmatched invoices"
            columns={invoiceColumns}
            rows={rows}
            rowKey={(row) => row.id}
            stale={stale}
            actions={
              can.change
                ? (row) => (
                    <Button
                      onClick={() =>
                        void navigate(`/batches/${batch.id}/match/new?invoice=${row.id}`)
                      }
                    >
                      <Search aria-hidden className="size-4" />
                      Find match
                    </Button>
                  )
                : undefined
            }
          />
        )}
      </QueryList>
    </>
  );
}

export function UnmatchedTransactions({ batch }: { batch: BatchDetail }) {
  const can = usePermissions().batch(batch);
  const navigate = useNavigate();
  const { params, page, setPage } = useListParams();
  const { filters, count, extra } = readFilters(params, openStatuses);
  const query = useBatchData(batch.id, "transactions", {
    page,
    ...rowQuery(filters),
    direction: "DEBIT",
  });
  return (
    <>
      <p className="text-muted">Only money going out is matched to invoices.</p>
      <ListFilterBar
        filters={filters}
        extra={extra}
        searchLabel="Search by description, reference or payee"
        dateLabel="Payment date"
        statuses={statusOptions}
      />
      <QueryList
        what="unmatched transactions"
        emptyTitle="No unmatched payments"
        query={query}
        page={page}
        onPage={setPage}
        filtered={count > 0}
        empty="Every payment is matched or waiting for approval."
      >
        {(rows, stale) => (
          <DataTable
            caption="Unmatched transactions"
            columns={paymentColumns}
            rows={rows}
            rowKey={(row) => row.id}
            stale={stale}
            actions={
              can.change
                ? (row) => (
                    <Button
                      onClick={() =>
                        void navigate(`/batches/${batch.id}/match/new?transaction=${row.id}`)
                      }
                    >
                      <Search aria-hidden className="size-4" />
                      Find match
                    </Button>
                  )
                : undefined
            }
          />
        )}
      </QueryList>
    </>
  );
}
