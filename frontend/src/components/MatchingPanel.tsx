import { CircleAlert, RefreshCw } from "lucide-react";
import { Link } from "react-router";
import { ApiError, errorMessage } from "../api/client";
import { useStartRun } from "../api/review";
import type { BatchDetail, BatchSummary } from "../api/types";
import { formatDateTime, plural } from "../lib/format";
import { aiWasUnavailable, matchingState, type MatchingState } from "../lib/matchingState";
import { Button } from "./Button";
import { cx } from "./cx";
import { ErrorBanner } from "./ErrorBanner";
import { ProgressBar } from "./ProgressBar";
import { useToast } from "./toastContext";
import { usePermissions } from "./userContext";

const explanations: Record<Exclude<MatchingState, "empty">, string> = {
  reading: "Matching can start when all documents have been read.",
  running: "Matching is running. You can keep working; the results appear by themselves.",
  never:
    "Matching has not run yet. Check the documents first, then run matching to pair invoices with payments and to look for problems.",
  failed: "The last run did not finish, so nothing was changed. Run matching again.",
  stale:
    "Documents or settings have changed since the last run. Run matching again to bring the results up to date.",
  current: "The results are up to date.",
};

type MatchingPanelProps = {
  batch: BatchDetail;
  summary: BatchSummary;
  /** Small form for pages that show results: says only what needs doing. */
  compact?: boolean;
};

/** Where matching stands, its last run, and the button to run it. */
export function MatchingPanel({ batch, summary, compact = false }: MatchingPanelProps) {
  const can = usePermissions().batch(batch);
  const state = matchingState(summary);
  const aiDown = aiWasUnavailable(summary) && state !== "running";
  if (state === "empty") return null;
  if (compact && state === "current" && !aiDown) return null;

  const attention = state === "never" || state === "failed" || state === "stale";
  const canRun = can.change && state !== "running" && state !== "reading";
  return (
    <section
      aria-label="Matching"
      className={cx(
        "flex flex-col gap-3 rounded-lg border bg-surface px-4 py-3.5",
        attention ? "border-l-4 border-line border-l-info" : "border-line",
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
        <div className="flex min-w-0 flex-1 basis-72 flex-col gap-1">
          {!compact && <h2 className="font-semibold">Matching</h2>}
          <p aria-live="polite">{explanations[state]}</p>
          {state === "running" && <RunProgress summary={summary} />}
          {!compact && <LastRun summary={summary} />}
          {!can.change && attention && batch.status !== "CLOSED" && (
            <p className="text-sm text-muted">A reviewer can run matching.</p>
          )}
        </div>
        {can.change && batch.status !== "CLOSED" && (
          <RunButton batchId={batch.id} disabled={!canRun} primary={attention} />
        )}
      </div>
      {aiDown && (
        <p className="flex gap-2 rounded-md bg-warn-soft px-3 py-2 text-warn">
          <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
          <span>
            The AI model was not available during the last run. The rules did all the matching, but
            unclear bank descriptions were not read and there are no AI explanations. Start Ollama
            and run matching again to add them.
          </span>
        </p>
      )}
      {!compact && state !== "never" && state !== "running" && (
        <NextSteps batchId={batch.id} summary={summary} />
      )}
    </section>
  );
}

function RunButton(props: { batchId: number; disabled: boolean; primary: boolean }) {
  const { batchId, disabled, primary } = props;
  const run = useStartRun(batchId, "matching");
  const toast = useToast();
  const alreadyRunning = run.error instanceof ApiError && run.error.code === "JOB_ALREADY_RUNNING";
  return (
    <div className="flex flex-col items-end gap-2 max-sm:w-full">
      <Button
        variant={primary ? "primary" : "secondary"}
        disabled={disabled}
        busy={run.isPending}
        className="max-sm:w-full"
        onClick={() =>
          run.mutate(undefined, {
            onSuccess: () => toast("Matching started"),
            onError: (error) => {
              if (error instanceof ApiError && error.code === "JOB_ALREADY_RUNNING") {
                toast("Matching is already running");
              }
            },
          })
        }
      >
        <RefreshCw aria-hidden className="size-4" />
        Run matching
      </Button>
      {run.error && !alreadyRunning ? <ErrorBanner message={errorMessage(run.error)} /> : null}
    </div>
  );
}

function RunProgress({ summary }: { summary: BatchSummary }) {
  const job = summary.matching.job;
  if (!job) return null;
  if (job.status === "QUEUED") return <p className="text-sm text-muted">Waiting to start…</p>;
  return (
    <div className="flex items-center gap-3">
      <ProgressBar label="Matching progress" value={job.progress} className="w-full max-w-md" />
      <span className="text-sm text-muted tabular-nums">{Math.round(job.progress * 100)}%</span>
    </div>
  );
}

function LastRun({ summary }: { summary: BatchSummary }) {
  const run = summary.matching.last_run;
  if (!run || run.status === "RUNNING") return null;
  const when = formatDateTime(run.finished_at ?? run.started_at);
  const who = run.started_by ? ` by ${run.started_by.display_name}` : "";
  const stats = run.stats;
  return (
    <p className="text-sm text-muted">
      Last run {when}
      {who}
      {run.status === "SUCCEEDED" && stats
        ? `: ${stats.auto_matched} matched automatically, ${stats.suggested} suggested, ${plural(stats.exceptions_open, "open exception")}.`
        : run.status === "FAILED"
          ? ": did not finish."
          : "."}
    </p>
  );
}

const linkClass =
  "inline-flex min-h-9 items-center gap-1 text-accent underline underline-offset-2 max-md:min-h-11";

/** Where people are needed, with links to the right tab. */
function NextSteps({ batchId, summary }: { batchId: number; summary: BatchSummary }) {
  const base = `/batches/${batchId}/reconciliation`;
  const invoices = summary.invoices.unmatched + summary.invoices.partially_matched;
  const payments = summary.transactions.unmatched_debits + summary.transactions.partially_matched;
  const steps = [
    { to: `${base}?tab=approval`, count: summary.matches.suggested, text: "to approve" },
    {
      to: `${base}?tab=invoices`,
      count: invoices,
      // Suggested ones are counted above, under "to approve".
      text:
        invoices === 1 ? "invoice unmatched or partly paid" : "invoices unmatched or partly paid",
    },
    {
      to: `${base}?tab=transactions`,
      count: payments,
      text:
        payments === 1 ? "payment unmatched or partly used" : "payments unmatched or partly used",
    },
  ].filter((step) => step.count > 0);
  if (steps.length === 0) {
    return summary.invoices.total > 0 ? <p>Every invoice and payment is matched.</p> : null;
  }
  return (
    <p className="flex flex-wrap items-center gap-x-5 max-md:gap-y-1">
      {steps.map((step) => (
        <Link key={step.to} to={step.to} className={linkClass}>
          <span className="font-semibold">{step.count}</span> {step.text}
        </Link>
      ))}
    </p>
  );
}
