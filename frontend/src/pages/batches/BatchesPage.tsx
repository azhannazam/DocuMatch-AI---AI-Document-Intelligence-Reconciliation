import { Plus } from "lucide-react";
import { useCallback, useState } from "react";
import { Link, useNavigate } from "react-router";
import { errorMessage } from "../../api/client";
import { PAGE_SIZE, useBatches } from "../../api/hooks";
import type { Batch, BatchStatus } from "../../api/types";
import { Button } from "../../components/Button";
import { DataTable, type Column } from "../../components/DataTable";
import { EmptyState } from "../../components/EmptyState";
import { ErrorBanner } from "../../components/ErrorBanner";
import { Select } from "../../components/Field";
import { FilterBar, SearchField } from "../../components/FilterBar";
import { Loading } from "../../components/Loading";
import { PageHeader, PrimaryAction } from "../../components/Page";
import { Pagination } from "../../components/Pagination";
import { BatchStatusChip } from "../../components/StatusChip";
import { usePermissions } from "../../components/userContext";
import { useListParams } from "../../hooks/useListParams";
import { formatDateTime, formatPeriod } from "../../lib/format";
import { batchStatus } from "../../lib/labels";
import { NewBatchDialog } from "./NewBatchDialog";

const columns: Column<Batch>[] = [
  {
    header: "Name",
    card: "title",
    cell: (batch) => (
      <Link
        to={`/batches/${batch.id}`}
        className="font-medium wrap-anywhere text-accent underline-offset-2 hover:underline max-md:inline-flex max-md:min-h-11 max-md:items-center"
      >
        {batch.name}
      </Link>
    ),
  },
  { header: "Status", card: "corner", cell: (batch) => <BatchStatusChip status={batch.status} /> },
  { header: "Documents", align: "right", cell: (batch) => batch.document_count },
  {
    header: "Open exceptions",
    align: "right",
    cell: (batch) =>
      batch.open_exceptions > 0 ? (
        <Link
          to={`/batches/${batch.id}/exceptions`}
          className="font-medium text-accent underline-offset-2 hover:underline max-md:inline-flex max-md:min-h-11 max-md:items-center"
        >
          {batch.open_exceptions}
          <span className="sr-only"> open exceptions in {batch.name}</span>
        </Link>
      ) : (
        <span className="text-muted">0</span>
      ),
  },
  { header: "Currency", hideBelow: "lg", cell: (batch) => batch.currency },
  {
    header: "Period",
    cell: (batch) => (
      <span className="lg:whitespace-nowrap">
        {formatPeriod(batch.period_start, batch.period_end)}
      </span>
    ),
  },
  {
    header: "Created",
    hideBelow: "xl",
    cell: (batch) => <span className="whitespace-nowrap">{formatDateTime(batch.created_at)}</span>,
  },
];

const filterStatuses: BatchStatus[] = ["OPEN", "PROCESSING", "READY_FOR_REVIEW", "CLOSED"];

export function BatchesPage() {
  const can = usePermissions();
  const navigate = useNavigate();
  const [creating, setCreating] = useState(false);
  const { params, page, setFilter, setPage, clear } = useListParams();
  const search = useCallback((value: string) => setFilter("q", value), [setFilter]);

  const q = params.get("q") ?? "";
  const status = filterStatuses.find((value) => value === params.get("status"));
  const { data, error, refetch, isPlaceholderData } = useBatches({ page, status, q });
  const filtered = Boolean(q || status);

  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        title="Batches"
        actions={
          can.createBatch && (
            <PrimaryAction>
              <Button variant="primary" onClick={() => setCreating(true)}>
                <Plus aria-hidden className="size-4" />
                New batch
              </Button>
            </PrimaryAction>
          )
        }
      />
      <FilterBar>
        <SearchField label="Search by name" value={q} onSearch={search} />
        <Select
          label="Status"
          value={status ?? ""}
          onChange={(event) => setFilter("status", event.target.value)}
          className="md:w-44"
        >
          <option value="">All</option>
          {filterStatuses.map((value) => (
            <option key={value} value={value}>
              {batchStatus[value].text}
            </option>
          ))}
        </Select>
        {filtered && <Button onClick={clear}>Clear filters</Button>}
      </FilterBar>

      {error && <ErrorBanner message={errorMessage(error)} onRetry={() => void refetch()} />}
      {!data && !error && <Loading label="Loading batches…" />}
      {data && data.items.length > 0 && (
        <DataTable
          caption="Batches"
          columns={columns}
          rows={data.items}
          rowKey={(batch) => batch.id}
          stale={isPlaceholderData}
        />
      )}
      {data?.items.length === 0 &&
        (filtered || page > 1 ? (
          <EmptyState title="Nothing matches">
            Change the search or the status filter to see other batches.
          </EmptyState>
        ) : (
          <EmptyState title="No batches yet">
            {can.createBatch
              ? "A batch holds the invoices, receipts and statements you want to check together. Create the first one to start."
              : "A reviewer or an admin can create the first one."}
          </EmptyState>
        ))}
      {data && <Pagination page={page} pageSize={PAGE_SIZE} total={data.total} onPage={setPage} />}

      {creating && (
        <NewBatchDialog
          onClose={() => setCreating(false)}
          onCreated={(batch) => navigate(`/batches/${batch.id}`)}
        />
      )}
    </div>
  );
}
