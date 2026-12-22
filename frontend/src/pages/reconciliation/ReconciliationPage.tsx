import { Plus } from "lucide-react";
import { useNavigate, useSearchParams } from "react-router";
import { useBatchSummary } from "../../api/review";
import type { BatchDetail, BatchSummary } from "../../api/types";
import { BatchGate } from "../../components/BatchGate";
import { Button } from "../../components/Button";
import { MatchingPanel } from "../../components/MatchingPanel";
import { Notice } from "../../components/Notice";
import { PageHeader } from "../../components/Page";
import { Tabs } from "../../components/Tabs";
import { usePermissions } from "../../components/userContext";
import { readTab, tabs, type Tab } from "./filters";
import { MatchList, SingleMatch } from "./MatchList";
import { UnmatchedInvoices, UnmatchedTransactions } from "./UnmatchedLists";

export function ReconciliationPage() {
  return <BatchGate>{(batch) => <Reconciliation batch={batch} />}</BatchGate>;
}

function counts(summary: BatchSummary | undefined): Partial<Record<Tab, number>> {
  if (!summary) return {};
  const { matches, invoices, transactions } = summary;
  return {
    matched: matches.auto_matched + matches.approved,
    approval: matches.suggested,
    invoices: invoices.unmatched + invoices.partially_matched,
    transactions: transactions.unmatched_debits + transactions.partially_matched,
    rejected: matches.rejected,
  };
}

/** The count beside a tab's name. Screen readers hear the count at the list instead. */
function Badge({ count, strong }: { count: number | undefined; strong: boolean }) {
  if (count === undefined) return null;
  return (
    <span
      aria-hidden
      className={
        strong && count > 0
          ? "rounded-sm bg-info-soft px-1.5 text-sm font-semibold text-info"
          : "rounded-sm bg-sunken px-1.5 text-sm font-normal text-muted"
      }
    >
      {count}
    </span>
  );
}

function Reconciliation({ batch }: { batch: BatchDetail }) {
  const can = usePermissions().batch(batch);
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const tab = readTab(params);
  const { data: summary } = useBatchSummary(batch.id);
  const count = counts(summary);
  const matchId = Number(params.get("match")) || undefined;

  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        title="Reconciliation"
        actions={
          can.change && (
            <Button onClick={() => void navigate(`/batches/${batch.id}/match/new`)}>
              <Plus aria-hidden className="size-4" />
              Match by hand
            </Button>
          )
        }
      />
      {batch.status === "CLOSED" && <Notice>This batch is closed and read-only.</Notice>}
      {summary && <MatchingPanel batch={batch} summary={summary} compact />}
      <Tabs
        label="Reconciliation results"
        scrollable
        tabs={tabs.map(({ key, label }) => ({
          key,
          label,
          badge: <Badge count={count[key]} strong={key === "approval"} />,
        }))}
        active={tab}
        // Each tab has its own filters and pages.
        onChange={(key: Tab) => setParams({ tab: key }, { replace: true })}
      >
        {matchId !== undefined ? (
          <SingleMatch batch={batch} id={matchId} />
        ) : tab === "invoices" ? (
          <UnmatchedInvoices batch={batch} />
        ) : tab === "transactions" ? (
          <UnmatchedTransactions batch={batch} />
        ) : (
          <MatchList key={tab} batch={batch} tab={tab} />
        )}
      </Tabs>
    </div>
  );
}
