import { useCallback } from "react";
import { Link, useSearchParams } from "react-router";
import { useBatchData } from "../../api/hooks";
import type { BatchDetail, InvoiceRow, ReceiptRow, TransactionRow } from "../../api/types";
import { BatchGate } from "../../components/BatchGate";
import { Button } from "../../components/Button";
import { DataTable, type Column } from "../../components/DataTable";
import { ConfidenceBadge } from "../../components/ConfidenceBadge";
import { cx, identifierClass } from "../../components/cx";
import { Select } from "../../components/Field";
import { FilterBar, SearchField } from "../../components/FilterBar";
import { DirectedMoney, Money } from "../../components/Money";
import { PageHeader } from "../../components/Page";
import { QueryList, type ListQuery } from "../../components/QueryList";
import { DocStatusChip, ReconciliationChip } from "../../components/StatusChip";
import { Tabs } from "../../components/Tabs";
import { useListParams } from "../../hooks/useListParams";
import { formatDate, plural } from "../../lib/format";
import { direction, docType, entries } from "../../lib/labels";
import { countRunning } from "../../lib/processing";

const tabs = [
  { key: "invoices", label: "Invoices" },
  { key: "receipts", label: "Receipts" },
  { key: "transactions", label: "Transactions" },
] as const;
type Tab = (typeof tabs)[number]["key"];

export function DataPage() {
  return <BatchGate>{(batch) => <Data batch={batch} />}</BatchGate>;
}

function Data({ batch }: { batch: BatchDetail }) {
  const [params, setParams] = useSearchParams();
  const tab = tabs.find(({ key }) => key === params.get("tab"))?.key ?? "invoices";
  const running = countRunning(batch.documents.by_status);
  return (
    <div className="flex flex-col gap-5">
      <PageHeader title="Data" />
      {running > 0 && (
        <p className="text-muted">
          {plural(running, "document is", "documents are")} still being processed. New rows appear
          here by themselves.
        </p>
      )}
      <Tabs
        label="Kinds of data"
        tabs={[...tabs]}
        active={tab}
        // Each kind has its own search, filters and pages.
        onChange={(key: Tab) => setParams({ tab: key }, { replace: true })}
      >
        {tab === "invoices" && <Invoices batchId={batch.id} />}
        {tab === "receipts" && <Receipts batchId={batch.id} />}
        {tab === "transactions" && <Transactions batchId={batch.id} />}
      </Tabs>
    </div>
  );
}

/* ---------- Shared parts ---------- */

type DocumentLinkProps = { id: number; missing?: string; children: string | null };

function DocumentLink({ id, missing, children }: DocumentLinkProps) {
  return (
    <Link
      to={`/documents/${id}`}
      className={cx(
        "font-medium text-accent underline-offset-2 hover:underline max-md:inline-block max-md:py-2.5",
        identifierClass(children || missing),
      )}
    >
      {children || missing}
    </Link>
  );
}

const orDash = (text: string | null) => <span className="wrap-anywhere">{text ?? "–"}</span>;
const dateOrDash = (date: string | null) => (
  <span className="whitespace-nowrap">{date ? formatDate(date) : "–"}</span>
);
const confidence = (row: { confidence: number | null }) => (
  <ConfidenceBadge value={row.confidence} empty="–" />
);
const fileName = (row: { filename: string }) => (
  <span className={cx("text-muted", identifierClass(row.filename))}>{row.filename}</span>
);
const identifierOrDash = (text: string | null) => (
  <span className={identifierClass(text)}>{text ?? "–"}</span>
);

type ListProps<T> = {
  caption: string;
  columns: Column<T>[];
  rowKey: (row: T) => number;
  query: ListQuery<T>;
  page: number;
  onPage: (page: number) => void;
  filtered: boolean;
  empty: string;
};

function List<T>({ caption, columns, rowKey, query, page, onPage, filtered, empty }: ListProps<T>) {
  return (
    <QueryList
      what={caption.toLowerCase()}
      query={query}
      page={page}
      onPage={onPage}
      filtered={filtered}
      empty={empty}
    >
      {(rows, stale) => (
        <DataTable caption={caption} columns={columns} rows={rows} rowKey={rowKey} stale={stale} />
      )}
    </QueryList>
  );
}

/** Search text and page number from the address. */
function useList() {
  const { params, page, setFilter, setPage } = useListParams();
  const search = useCallback((value: string) => setFilter("q", value), [setFilter]);
  return { params, page, setFilter, setPage, search, q: params.get("q") ?? "" };
}

/* ---------- Invoices ---------- */

const invoiceColumns: Column<InvoiceRow>[] = [
  {
    header: "Number",
    card: "title",
    cell: (row) => (
      <DocumentLink id={row.document_id} missing="No number">
        {row.invoice_number}
      </DocumentLink>
    ),
  },
  { header: "Supplier", cell: (row) => orDash(row.supplier_name) },
  { header: "Date", cell: (row) => dateOrDash(row.invoice_date) },
  { header: "Due", hideBelow: "lg", cell: (row) => dateOrDash(row.due_date) },
  {
    header: "Total",
    align: "right",
    cell: (row) => <Money value={row.total} currency={row.currency} />,
  },
  {
    header: "Payment",
    card: "corner",
    cell: (row) => <ReconciliationChip status={row.reconciliation_status} />,
  },
  { header: "Document", cell: (row) => <DocStatusChip status={row.document_status} /> },
  { header: "Confidence", hideBelow: "lg", cell: confidence },
  { header: "File", hideBelow: "xl", cell: fileName },
];

function Invoices({ batchId }: { batchId: number }) {
  const { page, setPage, search, q } = useList();
  const query = useBatchData(batchId, "invoices", { page, q });
  return (
    <>
      <FilterBar>
        <SearchField label="Search by number or supplier" value={q} onSearch={search} />
      </FilterBar>
      <List
        caption="Invoices"
        columns={invoiceColumns}
        rowKey={(row) => row.id}
        query={query}
        page={page}
        onPage={setPage}
        filtered={Boolean(q)}
        empty="Invoices are listed here once they have been read."
      />
    </>
  );
}

/* ---------- Receipts ---------- */

const receiptColumns: Column<ReceiptRow>[] = [
  {
    header: "Number",
    card: "title",
    cell: (row) => (
      <DocumentLink id={row.document_id} missing="No number">
        {row.receipt_number}
      </DocumentLink>
    ),
  },
  { header: "Paid to", cell: (row) => orDash(row.payee_name) },
  { header: "Payment date", cell: (row) => dateOrDash(row.payment_date) },
  {
    header: "Amount",
    align: "right",
    cell: (row) => <Money value={row.amount} currency={row.currency} />,
  },
  {
    header: "Status",
    card: "corner",
    cell: (row) => <DocStatusChip status={row.document_status} />,
  },
  { header: "Confidence", hideBelow: "lg", cell: confidence },
  { header: "File", hideBelow: "xl", cell: fileName },
];

function Receipts({ batchId }: { batchId: number }) {
  const { page, setPage, search, q } = useList();
  const query = useBatchData(batchId, "receipts", { page, q });
  return (
    <>
      <FilterBar>
        <SearchField label="Search by number or payee" value={q} onSearch={search} />
      </FilterBar>
      <List
        caption="Receipts"
        columns={receiptColumns}
        rowKey={(row) => row.id}
        query={query}
        page={page}
        onPage={setPage}
        filtered={Boolean(q)}
        empty="Receipts are listed here once they have been read."
      />
    </>
  );
}

/* ---------- Transactions ---------- */

const transactionColumns: Column<TransactionRow>[] = [
  { header: "Date", cell: (row) => dateOrDash(row.txn_date) },
  {
    header: "Description",
    card: "title",
    cell: (row) => (
      <>
        <DocumentLink id={row.document_id}>{row.description}</DocumentLink>
        {row.twin_of !== null && (
          <span className="block text-sm font-normal text-muted">
            Same payment as on the other list; counted once
          </span>
        )}
      </>
    ),
  },
  { header: "Reference", hideBelow: "lg", cell: (row) => identifierOrDash(row.reference) },
  { header: "Type", cell: (row) => direction[row.direction] },
  {
    header: "Amount",
    align: "right",
    cell: (row) => (
      <DirectedMoney value={row.amount} direction={row.direction} currency={row.currency} />
    ),
  },
  {
    header: "Matching",
    hideBelow: "lg",
    cell: (row) =>
      row.direction === "DEBIT" && row.twin_of === null ? (
        <ReconciliationChip status={row.reconciliation_status} />
      ) : (
        <span className="text-muted">–</span>
      ),
  },
  { header: "File", hideBelow: "xl", cell: fileName },
];

function Transactions({ batchId }: { batchId: number }) {
  const { params, page, setFilter, setPage, search, q } = useList();
  const [, setParams] = useSearchParams();
  const chosen = entries(direction).find(([key]) => key === params.get("direction"))?.[0];
  const sources = ["BANK_STATEMENT", "TRANSACTION_LISTING"] as const;
  const source = sources.find((key) => key === params.get("source_type"));
  const filtered = Boolean(q || chosen || source);
  const query = useBatchData(batchId, "transactions", {
    page,
    q,
    direction: chosen,
    source_type: source,
    include_twins: true,
  });
  return (
    <>
      <FilterBar>
        <SearchField label="Search transactions" value={q} onSearch={search} />
        <Select
          label="Type"
          value={chosen ?? ""}
          onChange={(event) => setFilter("direction", event.target.value)}
          className="md:w-48"
        >
          <option value="">All</option>
          <option value="DEBIT">Debit (money out)</option>
          <option value="CREDIT">Credit (money in)</option>
        </Select>
        <Select
          label="Source"
          value={source ?? ""}
          onChange={(event) => setFilter("source_type", event.target.value)}
          className="md:w-48"
        >
          <option value="">All</option>
          {sources.map((key) => (
            <option key={key} value={key}>
              {docType[key]}
            </option>
          ))}
        </Select>
        {filtered && (
          <Button onClick={() => setParams({ tab: "transactions" }, { replace: true })}>
            Clear filters
          </Button>
        )}
      </FilterBar>
      <List
        caption="Transactions"
        columns={transactionColumns}
        rowKey={(row) => row.id}
        query={query}
        page={page}
        onPage={setPage}
        filtered={filtered}
        empty="Rows of bank statements and transaction listings are listed here once they have been read."
      />
    </>
  );
}
