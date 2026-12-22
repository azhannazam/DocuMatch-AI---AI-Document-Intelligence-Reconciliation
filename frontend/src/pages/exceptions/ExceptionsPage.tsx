import { RefreshCw } from "lucide-react";
import { useCallback, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router";
import { errorMessage } from "../../api/client";
import { MAX_BULK, useBatchSummary, useExceptions, useStartRun } from "../../api/review";
import type { BatchDetail, ExceptionRow, ExceptionStatus, Severity } from "../../api/types";
import { ActionBar } from "../../components/ActionBar";
import { BatchGate } from "../../components/BatchGate";
import { Button } from "../../components/Button";
import { Select } from "../../components/Field";
import { FilterBar, SearchField } from "../../components/FilterBar";
import { MatchingPanel } from "../../components/MatchingPanel";
import { Notice } from "../../components/Notice";
import { PageHeader } from "../../components/Page";
import { QueryList } from "../../components/QueryList";
import { useToast } from "../../components/toastContext";
import { usePermissions } from "../../components/userContext";
import { useListParams } from "../../hooks/useListParams";
import { useReviewKeys } from "../../hooks/useReviewKeys";
import { entries } from "../../lib/labels";
import { exceptionStatus, exceptionTypes, severities, severity } from "../../lib/reviewLabels";
import { BulkDialog, ExceptionDialog } from "./ExceptionDialogs";
import { ExceptionGroups } from "./ExceptionGroups";

// One page holds as many as can be decided at once.
const QUEUE_SIZE = MAX_BULK;

export function ExceptionsPage() {
  return <BatchGate>{(batch) => <Exceptions batch={batch} />}</BatchGate>;
}

const statuses = entries(exceptionStatus).map(([key]) => key);

/** Filters from the address. Without a status, the open ones are shown: they wait for a person. */
function readFilters(params: URLSearchParams) {
  const status = params.get("status");
  const chosenStatus: ExceptionStatus[] =
    status === "ALL" ? [] : [statuses.find((key) => key === status) ?? "OPEN"];
  const level = severities.find((key) => key === params.get("severity"));
  const type = params.get("type");
  return {
    status: chosenStatus,
    statusValue: status === "ALL" ? "ALL" : (chosenStatus[0] ?? "OPEN"),
    severity: level ? [level] : ([] as Severity[]),
    type: type && type in exceptionTypes ? [type] : [],
    q: params.get("q") ?? "",
  };
}

type Pending =
  | { kind: "bulk"; decision: "approve" | "reject"; ids: number[] }
  | { kind: "one"; decision: "approve" | "reject"; row: ExceptionRow }
  | null;

function Exceptions({ batch }: { batch: BatchDetail }) {
  const can = usePermissions().batch(batch);
  const toast = useToast();
  const { params, page, setFilter, setPage } = useListParams();
  const [, setParams] = useSearchParams();
  const filters = readFilters(params);
  const query = useExceptions(batch.id, {
    page,
    page_size: QUEUE_SIZE,
    status: filters.status,
    severity: filters.severity,
    type: filters.type,
    q: filters.q,
  });
  const { data: summary } = useBatchSummary(batch.id);
  const check = useStartRun(batch.id, "validation");
  const [chosen, setChosen] = useState<ReadonlySet<number>>(new Set());
  const [pending, setPending] = useState<Pending>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const search = useCallback((value: string) => setFilter("q", value), [setFilter]);

  const rows = useMemo(() => query.data?.items ?? [], [query.data]);
  // Only open exceptions on this page can be chosen: others were decided meanwhile.
  const selectable = can.change ? rows.filter((row) => row.status === "OPEN") : [];
  const selected = selectable.filter((row) => chosen.has(row.id)).map((row) => row.id);
  const filtered =
    filters.statusValue !== "OPEN" ||
    filters.severity.length + filters.type.length > 0 ||
    !!filters.q;

  const onKey = useCallback(
    (key: "a" | "r", item: string | null) => {
      const decision = key === "a" ? "approve" : "reject";
      if (selected.length > 0) {
        setPending({ kind: "bulk", decision, ids: selected });
        return;
      }
      const row = rows.find((candidate) => String(candidate.id) === item);
      if (row?.status === "OPEN") setPending({ kind: "one", decision, row });
    },
    [rows, selected],
  );
  const keys = useReviewKeys(listRef, can.change && pending === null, onKey);
  const change = (name: string, value: string) => {
    setChosen(new Set());
    setFilter(name, value);
  };

  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        title="Exceptions"
        actions={
          can.change && (
            <Button
              busy={check.isPending}
              onClick={() =>
                check.mutate(undefined, { onSuccess: () => toast("Checking the batch again") })
              }
            >
              <RefreshCw aria-hidden className="size-4" />
              Check again
            </Button>
          )
        }
      />
      {check.error ? <Notice>{errorMessage(check.error)}</Notice> : null}
      {batch.status === "CLOSED" && <Notice>This batch is closed and read-only.</Notice>}
      {summary && <MatchingPanel batch={batch} summary={summary} compact />}
      <p className="text-muted">
        The checks look for things that need a person: duplicates, amounts that do not agree,
        missing documents and unusual payments. They are hints, not proof of fraud.
      </p>

      <FilterBar>
        <SearchField label="Search exceptions" value={filters.q} onSearch={search} />
        <Select
          label="Status"
          value={filters.statusValue}
          onChange={(event) =>
            change("status", event.target.value === "OPEN" ? "" : event.target.value)
          }
          className="md:w-40"
        >
          {entries(exceptionStatus).map(([key, { text }]) => (
            <option key={key} value={key}>
              {text}
            </option>
          ))}
          <option value="ALL">All</option>
        </Select>
        <Select
          label="Priority"
          value={filters.severity[0] ?? ""}
          onChange={(event) => change("severity", event.target.value)}
          className="md:w-36"
        >
          <option value="">All</option>
          {severities.map((key) => (
            <option key={key} value={key}>
              {severity[key].text}
            </option>
          ))}
        </Select>
        <Select
          label="Type"
          value={filters.type[0] ?? ""}
          onChange={(event) => change("type", event.target.value)}
          className="col-span-2 md:w-60"
        >
          <option value="">All</option>
          {Object.entries(exceptionTypes).map(([key, { title }]) => (
            <option key={key} value={key}>
              {title}
              {summary?.exceptions.by_type[key] ? ` (${summary.exceptions.by_type[key]} open)` : ""}
            </option>
          ))}
        </Select>
        {filtered && (
          <Button
            onClick={() => {
              setChosen(new Set());
              setParams({}, { replace: true });
            }}
          >
            Clear filters
          </Button>
        )}
      </FilterBar>

      {keys && rows.length > 0 && (
        <p className="-mb-2 text-sm text-muted">
          J and K move between exceptions, A approves, R rejects.
        </p>
      )}
      <QueryList
        what="exceptions"
        query={query}
        page={page}
        pageSize={QUEUE_SIZE}
        onPage={(next) => {
          setChosen(new Set());
          setPage(next);
        }}
        filtered={filtered}
        emptyTitle="No open exceptions"
        empty={
          summary?.matching.last_run
            ? "Nothing waits for a decision. Choose another status to see decided ones."
            : "Exceptions are found when matching runs."
        }
      >
        {(items, stale) => (
          <div ref={listRef} tabIndex={-1} className="outline-none">
            <ExceptionGroups
              rows={items}
              stale={stale}
              selectable={can.change}
              chosen={chosen}
              onChoose={setChosen}
            />
          </div>
        )}
      </QueryList>

      {selected.length > 0 && (
        <ActionBar label="Decide the chosen exceptions">
          <div className="flex flex-wrap items-center justify-end gap-x-4 gap-y-2">
            <p className="min-w-0 flex-1 basis-40 font-medium" aria-live="polite">
              {selected.length} chosen
            </p>
            <Button onClick={() => setChosen(new Set())}>Clear choice</Button>
            <div className="flex gap-2 max-md:w-full max-md:*:flex-1">
              <Button
                onClick={() => setPending({ kind: "bulk", decision: "reject", ids: selected })}
              >
                Reject
              </Button>
              <Button
                variant="primary"
                onClick={() => setPending({ kind: "bulk", decision: "approve", ids: selected })}
              >
                Approve
              </Button>
            </div>
          </div>
        </ActionBar>
      )}

      {pending?.kind === "bulk" && (
        <BulkDialog
          batchId={batch.id}
          ids={pending.ids}
          decision={pending.decision}
          onClose={() => setPending(null)}
          onDone={() => {
            setPending(null);
            setChosen(new Set());
            listRef.current?.focus();
          }}
        />
      )}
      {pending?.kind === "one" && (
        <ExceptionDialog
          exception={pending.row}
          action={pending.decision}
          onClose={() => setPending(null)}
        />
      )}
    </div>
  );
}
