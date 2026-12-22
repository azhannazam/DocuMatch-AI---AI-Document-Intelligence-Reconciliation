import { ShieldCheck, X } from "lucide-react";
import { useSearchParams } from "react-router";
import { errorMessage } from "../../api/client";
import { useAuditEntries, useAuditVocabulary, useVerifyChain } from "../../api/reporting";
import type { ActorType, ChainCheck } from "../../api/types";
import { Button } from "../../components/Button";
import { ErrorBanner } from "../../components/ErrorBanner";
import { Input, Select } from "../../components/Field";
import { FilterBar } from "../../components/FilterBar";
import { PageHeader } from "../../components/Page";
import { QueryList } from "../../components/QueryList";
import { usePermissions } from "../../components/userContext";
import { useListParams } from "../../hooks/useListParams";
import { formatDateTime, localDayBound } from "../../lib/format";
import { entries } from "../../lib/labels";
import { AuditEntryItem } from "./AuditEntryItem";
import { actorTypes, humanize } from "./auditLabels";

const DATE = /^\d{4}-\d{2}-\d{2}$/;

function positive(value: string | null): number | undefined {
  return value && /^[1-9]\d{0,14}$/.test(value) ? Number(value) : undefined;
}

/** Filters from the address, so that other pages can link to a part of the log. */
function readFilters(params: URLSearchParams) {
  const actor = params.get("actor_type");
  const from = params.get("occurred_from") ?? "";
  const to = params.get("occurred_to") ?? "";
  return {
    action: params.get("action") ?? "",
    actorType: actor && actor in actorTypes ? (actor as ActorType) : undefined,
    from: DATE.test(from) ? from : "",
    to: DATE.test(to) ? to : "",
    batchId: positive(params.get("batch_id")),
    entityType: params.get("entity_type") ?? "",
    entityId: positive(params.get("entity_id")),
  };
}

export function AuditPage() {
  const can = usePermissions();
  const { params, page, setFilter, setPage, clear } = useListParams();
  const [, setParams] = useSearchParams();
  const filters = readFilters(params);
  // Dates the other way round would find nothing; say so instead of asking the server.
  const rangeError =
    filters.from && filters.to && filters.from > filters.to
      ? "Must be on or after the From date."
      : undefined;
  const query = useAuditEntries({
    page,
    action: filters.action || undefined,
    actor_type: filters.actorType,
    // The address keeps the days the user picked; the server gets the user's own days as instants.
    occurred_from: localDayBound(filters.from, "start"),
    occurred_to: rangeError ? undefined : localDayBound(filters.to, "end"),
    batch_id: filters.batchId,
    entity_type: filters.entityType || undefined,
    entity_id: filters.entityId,
  });
  const vocabulary = useAuditVocabulary();
  const verify = useVerifyChain();
  const filtered = [...params.keys()].some((key) => key !== "page");
  const batchName = query.data?.items.find((item) => item.batch_id === filters.batchId)?.batch_name;

  const actions = vocabulary.data?.actions ?? [];
  // Keep a chosen action selectable while the list loads, or if it is no longer offered.
  const actionChoices =
    filters.action && !actions.includes(filters.action) ? [filters.action, ...actions] : actions;

  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        title="Audit log"
        actions={
          can.verifyAudit && (
            <Button busy={verify.isPending} onClick={() => verify.mutate()}>
              <ShieldCheck aria-hidden className="size-4" />
              Verify chain
            </Button>
          )
        }
      />
      <div aria-live="polite" className="empty:hidden">
        {verify.data && <ChainResult check={verify.data} />}
      </div>
      {verify.error ? <ErrorBanner message={errorMessage(verify.error)} /> : null}
      <p className="text-muted">
        Every change to business data is recorded here, by a person, the system or the AI. The app
        never changes or removes an entry, and each one is linked to the one before it, so a change
        made behind the app&apos;s back can be found, except the removal of the newest entries.
      </p>

      <FilterBar>
        <Select
          label="Action"
          value={filters.action}
          onChange={(event) => setFilter("action", event.target.value)}
          className="col-span-2 md:w-60"
        >
          <option value="">All</option>
          {actionChoices.map((action) => (
            <option key={action} value={action}>
              {humanize(action)}
            </option>
          ))}
        </Select>
        <Select
          label="Actor"
          value={filters.actorType ?? ""}
          onChange={(event) => setFilter("actor_type", event.target.value)}
          className="col-span-2 md:w-36"
        >
          <option value="">All</option>
          {entries(actorTypes).map(([key, text]) => (
            <option key={key} value={key}>
              {text}
            </option>
          ))}
        </Select>
        <Input
          type="date"
          label="From"
          value={filters.from}
          max={filters.to || undefined}
          onChange={(event) => setFilter("occurred_from", event.target.value)}
          className="md:w-44"
        />
        <Input
          type="date"
          label="To"
          value={filters.to}
          min={filters.from || undefined}
          error={rangeError}
          onChange={(event) => setFilter("occurred_to", event.target.value)}
          className="md:w-44"
        />
        {filtered && (
          <Button onClick={clear} className="col-span-2 md:col-span-1">
            Clear filters
          </Button>
        )}
      </FilterBar>
      {vocabulary.error ? (
        <ErrorBanner
          message={`The list of actions could not be loaded. ${errorMessage(vocabulary.error)}`}
          onRetry={() => void vocabulary.refetch()}
        />
      ) : null}

      {(filters.batchId !== undefined || filters.entityType) && (
        <ul aria-label="Also filtered by" className="flex flex-wrap gap-2">
          {filters.batchId !== undefined && (
            <ScopeChip
              text={`Batch: ${batchName ?? `#${filters.batchId}`}`}
              onRemove={() => setFilter("batch_id", "")}
            />
          )}
          {filters.entityType && (
            <ScopeChip
              text={`${humanize(filters.entityType)}${filters.entityId ? ` #${filters.entityId}` : ""}`}
              onRemove={() => {
                const next = new URLSearchParams(params);
                for (const key of ["entity_type", "entity_id", "page"]) next.delete(key);
                setParams(next, { replace: true });
              }}
            />
          )}
        </ul>
      )}

      <QueryList
        what="audit entries"
        query={query}
        page={page}
        onPage={setPage}
        filtered={filtered}
        emptyTitle="No audit entries yet"
        empty="Entries appear here as soon as anyone creates or changes a batch, a document, a match or an exception."
      >
        {(items, stale) => (
          <ol
            aria-label="Audit entries, newest first"
            aria-busy={stale}
            className={stale ? "flex flex-col gap-2 opacity-60" : "flex flex-col gap-2"}
          >
            {items.map((entry) => (
              <AuditEntryItem key={entry.id} entry={entry} />
            ))}
          </ol>
        )}
      </QueryList>
    </div>
  );
}

function ChainResult({ check }: { check: ChainCheck }) {
  const total = check.total_entries ?? check.entries;
  const count = (n: number) => `${n.toLocaleString("en-GB")} ${n === 1 ? "entry" : "entries"}`;
  const when = `Checked on ${formatDateTime(check.checked_at)}.`;
  if (check.valid) {
    const unchanged =
      total === 1
        ? "the 1 entry has not been changed"
        : `none of the ${count(total)} has been changed`;
    return (
      <div className="flex flex-col gap-1 rounded-md border-l-4 border-ok bg-ok-soft px-3 py-2.5 wrap-anywhere">
        <p>
          <span className="font-semibold">The chain is intact:</span> {unchanged}, and none is
          missing between them. Removing the newest entries cannot be detected this way; note the
          newest entry&apos;s fingerprint to check that later. {when}
        </p>
        {check.head_hash && (
          <p className="text-sm">
            Newest entry&apos;s fingerprint:{" "}
            <code className="font-mono break-all">{check.head_hash}</code>
          </p>
        )}
      </div>
    );
  }
  return (
    <p className="rounded-md border-l-4 border-bad bg-bad-soft px-3 py-2.5 wrap-anywhere">
      <span className="font-semibold">
        The chain is broken
        {check.first_invalid_id === null ? "." : ` at entry #${check.first_invalid_id}.`}
      </span>{" "}
      That entry, or the one before it, was changed or removed outside the app. Entries after it
      cannot be trusted either. The log has {count(total)}. {when}
    </p>
  );
}

function ScopeChip({ text, onRemove }: { text: string; onRemove: () => void }) {
  return (
    <li className="flex items-center gap-1 rounded-md border border-line-strong bg-surface py-0.5 pr-0.5 pl-2.5">
      <span className="wrap-anywhere">{text}</span>
      <button
        type="button"
        aria-label={`Remove filter ${text}`}
        onClick={onRemove}
        className="inline-flex size-8 shrink-0 items-center justify-center rounded-sm text-muted hover:bg-sunken hover:text-ink pointer-coarse:size-10"
      >
        <X aria-hidden className="size-4" />
      </button>
    </li>
  );
}
