import { useRef, useState } from "react";
import { useSearchParams } from "react-router";
import { ApiError, errorMessage } from "../../api/client";
import { useMatch, useMatches } from "../../api/review";
import type { BatchDetail, Match } from "../../api/types";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";
import { ErrorBanner } from "../../components/ErrorBanner";
import { Loading } from "../../components/Loading";
import { QueryList } from "../../components/QueryList";
import { usePermissions } from "../../components/userContext";
import { useListParams } from "../../hooks/useListParams";
import { useFocusAfterRemoval, useReviewKeys } from "../../hooks/useReviewKeys";
import { plural } from "../../lib/format";
import { matchStatus } from "../../lib/reviewLabels";
import { matchStatuses, readFilters, toQuery } from "./filters";
import { ListFilterBar } from "./ListFilterBar";
import { MatchDialog, type MatchAction } from "./MatchDialogs";
import { MatchItem } from "./MatchItem";

type MatchListProps = { batch: BatchDetail; tab: "matched" | "approval" | "rejected" };

const empty = {
  matched: "Matches appear here once matching has run, or when you match by hand.",
  approval: "Nothing waits for approval. Suggestions appear here when matching is not sure.",
  rejected: "Matches that you or others rejected are kept here.",
};

export function MatchList({ batch, tab }: MatchListProps) {
  const canDecide = usePermissions().batch(batch).change;
  const { params, page, setPage } = useListParams();
  const statuses = matchStatuses[tab];
  const { filters, count, extra } = readFilters(params, tab === "matched" ? statuses : []);
  const query = useMatches(batch.id, { page, ...toQuery(filters, statuses) });
  const [dialog, setDialog] = useState<{ match: Match; action: MatchAction } | null>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const keys = useReviewKeys(listRef, dialog === null);
  const remember = useFocusAfterRemoval(listRef, query.data?.items.map((item) => item.id) ?? []);
  const total = query.data?.total;

  return (
    <>
      <ListFilterBar
        filters={filters}
        extra={extra}
        searchLabel="Search by supplier, invoice number or reference"
        dateLabel="Payment date"
        withScore
        statuses={
          tab === "matched"
            ? statuses.map((value) => ({ value, text: matchStatus[value].text }))
            : undefined
        }
      />
      {total !== undefined && total > 0 && (
        <p className="-mb-1 flex flex-wrap justify-between gap-x-4 text-sm text-muted">
          <span aria-live="polite">{plural(total, "match", "matches")}</span>
          {keys && canDecide && (
            <span>
              J and K move between matches
              {tab === "approval" && ", A approves, R rejects"}
            </span>
          )}
        </p>
      )}
      <QueryList
        what="matches"
        query={query}
        page={page}
        onPage={setPage}
        filtered={count > 0}
        emptyTitle={tab === "approval" ? "Nothing to approve" : undefined}
        empty={empty[tab]}
      >
        {(matches, stale) => (
          <ul
            ref={listRef}
            tabIndex={-1}
            aria-label="Matches"
            aria-busy={stale}
            className="flex flex-col gap-3 outline-none"
          >
            {matches.map((match) => (
              <MatchItem
                key={match.id}
                match={match}
                canDecide={canDecide}
                onAction={(chosen, action, opener) => {
                  remember(opener);
                  setDialog({ match: chosen, action });
                }}
              />
            ))}
          </ul>
        )}
      </QueryList>
      {dialog && <MatchDialog {...dialog} onClose={() => setDialog(null)} />}
    </>
  );
}

/** One match from a link, such as from an exception. */
export function SingleMatch({ batch, id }: { batch: BatchDetail; id: number }) {
  const [, setParams] = useSearchParams();
  const showAll = () =>
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        next.delete("match");
        return next;
      },
      { replace: true },
    );
  return <OneMatch batch={batch} id={id} onShowAll={showAll} />;
}

function OneMatch(props: { batch: BatchDetail; id: number; onShowAll: () => void }) {
  const { batch, id, onShowAll } = props;
  const canDecide = usePermissions().batch(batch).change;
  const { data, error, refetch } = useMatch(id);
  const [dialog, setDialog] = useState<{ match: Match; action: MatchAction } | null>(null);
  const showAll = (
    <Button className="self-start" onClick={onShowAll}>
      Show all matches
    </Button>
  );
  if (error instanceof ApiError && error.status === 404) {
    return (
      <EmptyState title="This match is no longer there" action={showAll}>
        Someone may have removed it, or matching ran again.
      </EmptyState>
    );
  }
  if (error) return <ErrorBanner message={errorMessage(error)} onRetry={() => void refetch()} />;
  if (!data) return <Loading label="Loading match…" />;
  return (
    <>
      {showAll}
      <ul aria-label="Matches" className="flex flex-col gap-3">
        <MatchItem
          match={data}
          canDecide={canDecide}
          initiallyOpen
          onAction={(match, action) => setDialog({ match, action })}
        />
      </ul>
      {dialog && <MatchDialog {...dialog} onClose={() => setDialog(null)} />}
    </>
  );
}
