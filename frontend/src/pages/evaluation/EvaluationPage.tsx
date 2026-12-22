import { Play } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router";
import { errorMessage } from "../../api/client";
import { useEvalDatasets, useEvalRun, useEvalRuns, useStartEvalRun } from "../../api/reporting";
import type { EvalRun } from "../../api/types";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { EmptyState } from "../../components/EmptyState";
import { ErrorBanner } from "../../components/ErrorBanner";
import { Select } from "../../components/Field";
import { Loading } from "../../components/Loading";
import { PageHeader } from "../../components/Page";
import { ProgressBar } from "../../components/ProgressBar";
import { StatusChip } from "../../components/StatusChip";
import { useToast } from "../../components/toastContext";
import { usePermissions } from "../../components/userContext";
import { formatDateTime, formatDuration } from "../../lib/format";
import { FailedItems } from "./FailedItems";
import { headline, runSources, runStatus, secondary } from "./metrics";
import { MetricTiles } from "./MetricTiles";
import { RunChart } from "./RunChart";
import { Fact, RunEnvironment } from "./RunEnvironment";

export function EvaluationPage() {
  const can = usePermissions();
  const [params, setParams] = useSearchParams();
  const [confirming, setConfirming] = useState(false);
  const runs = useEvalRuns();
  const items = runs.data?.items;
  const wanted = Number(params.get("run"));
  // The run in the address, or the newest.
  const chosen = items?.find((run) => run.id === wanted) ?? items?.[0];
  const choose = (id: number) => setParams({ run: String(id) }, { replace: true });

  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        title="Evaluation"
        actions={
          can.runEvaluation && (
            <Button variant="primary" onClick={() => setConfirming(true)}>
              <Play aria-hidden className="size-4" />
              Start run
            </Button>
          )
        }
      />
      <p className="text-muted">
        A run reads a labelled set of synthetic documents with the same pipeline as a batch, and
        compares what the AI produced with the right answers. The documents are made up, so the
        figures may not carry over to real documents.
      </p>

      {runs.error && (
        <ErrorBanner message={errorMessage(runs.error)} onRetry={() => void runs.refetch()} />
      )}
      {!runs.data && !runs.error && <Loading label="Loading evaluation runs…" />}
      {items?.length === 0 && (
        <EmptyState title="No evaluation has been run yet">
          {can.runEvaluation
            ? "Start a run to measure how well the AI reads and matches the test documents. Results appear here when it ends."
            : "An admin can start a run here, or run evaluation/run_eval.py on the host computer. Results appear here when it ends."}
        </EmptyState>
      )}
      {items && chosen && (
        <>
          <Select
            label="Run"
            value={chosen.id}
            onChange={(event) => choose(Number(event.target.value))}
            className="md:w-md"
          >
            {items.map((run) => (
              <option key={run.id} value={run.id}>
                {`#${run.id}, ${formatDateTime(run.started_at)}, ${run.model_name} (${runStatus[run.status].text.toLowerCase()})`}
              </option>
            ))}
          </Select>
          <ChosenRun key={chosen.id} listed={chosen} runs={items} />
        </>
      )}

      {confirming && (
        <StartRunDialog
          onClose={() => setConfirming(false)}
          onStarted={(run) => {
            setConfirming(false);
            choose(run.id);
          }}
        />
      )}
    </div>
  );
}

/** The chosen run in full. Until its detail arrives, the list's copy is shown. */
function ChosenRun({ listed, runs }: { listed: EvalRun; runs: EvalRun[] }) {
  const detail = useEvalRun(listed.id);
  const run = detail.data ?? listed;
  return (
    <>
      {detail.error && (
        <ErrorBanner message={errorMessage(detail.error)} onRetry={() => void detail.refetch()} />
      )}
      <RunState run={run} />
      {run.status === "SUCCEEDED" && run.metrics && (
        <>
          <section aria-labelledby="headline" className="flex flex-col gap-3">
            <h2 id="headline" className="text-lg font-semibold">
              Results of run #{run.id}
            </h2>
            <MetricTiles label="Headline figures" definitions={headline} metrics={run.metrics} />
            <MetricTiles label="More figures" definitions={secondary} metrics={run.metrics} />
          </section>
          <RunChart runs={runs} selectedId={run.id} />
          <FailedItems runId={run.id} />
        </>
      )}
      <RunDetails run={run} />
    </>
  );
}

function RunState({ run }: { run: EvalRun }) {
  if (run.status === "RUNNING") {
    const progress = run.progress ?? 0;
    return (
      <section
        aria-label="Progress"
        className="flex flex-col gap-2 rounded-lg border border-l-4 border-line border-l-info bg-surface px-4 py-3.5"
      >
        <p aria-live="polite">
          <span className="font-semibold">Run #{run.id} is running</span>
          {run.progress !== null && `: ${Math.round(progress * 100)}% done`}. It uses the local
          model, so the app is slower until it ends. The figures appear here when it is done.
        </p>
        <ProgressBar label="Evaluation progress" value={progress} className="w-full max-w-xl" />
      </section>
    );
  }
  if (run.status === "FAILED") {
    return (
      <ErrorBanner
        message={`Run #${run.id} did not finish, so it has no figures. ${run.error_message ?? ""}`.trim()}
      />
    );
  }
  if (!run.metrics) {
    return <ErrorBanner message={`Run #${run.id} finished but its figures are missing.`} />;
  }
  return null;
}

/** What the figures depend on, so that a run can be repeated and compared (FR-EV-3). */
function RunDetails({ run }: { run: EvalRun }) {
  const duration = run.finished_at && Date.parse(run.finished_at) - Date.parse(run.started_at);
  return (
    <section aria-labelledby="run-details" className="flex flex-col gap-3">
      <h2 id="run-details" className="flex flex-wrap items-center gap-2 text-lg font-semibold">
        Run #{run.id}
        <StatusChip tone={runStatus[run.status].tone}>{runStatus[run.status].text}</StatusChip>
      </h2>
      <dl className="grid gap-x-6 gap-y-3 rounded-lg border border-line bg-surface px-4 py-3.5 sm:grid-cols-2 lg:grid-cols-3">
        <Fact label="Model">{run.model_name}</Fact>
        <Fact label="Prompt version">{run.prompt_version}</Fact>
        <Fact label="OCR engine">{run.ocr_engine}</Fact>
        <Fact label="Dataset">
          {run.dataset_name} {run.dataset_version}
          <span className="block text-sm font-normal text-muted">{run.n_documents} documents</span>
        </Fact>
        <Fact label="Git commit">
          {run.git_commit ? <code className="font-mono">{run.git_commit}</code> : "Not known"}
        </Fact>
        <Fact label="Started from">{runSources[run.source]}</Fact>
        <Fact label="Started">{formatDateTime(run.started_at)}</Fact>
        <Fact label="Finished">
          {run.finished_at ? formatDateTime(run.finished_at) : "Not yet"}
          {typeof duration === "number" && duration > 0 && (
            <span className="block text-sm font-normal text-muted">
              after {formatMinutes(duration)}
            </span>
          )}
        </Fact>
      </dl>
      {run.environment && <RunEnvironment environment={run.environment} />}
    </section>
  );
}

function formatMinutes(milliseconds: number): string {
  const minutes = Math.round(milliseconds / 60_000);
  return minutes < 1 ? formatDuration(milliseconds) : `${minutes} min`;
}

type StartRunDialogProps = { onClose: () => void; onStarted: (run: EvalRun) => void };

function StartRunDialog({ onClose, onStarted }: StartRunDialogProps) {
  const start = useStartEvalRun();
  const toast = useToast();
  const datasets = useEvalDatasets(true);
  const [version, setVersion] = useState("");
  const available = datasets.data?.filter((dataset) => dataset.available) ?? [];

  return (
    <ConfirmDialog
      title="Start an evaluation run?"
      confirmLabel="Start run"
      busy={start.isPending}
      error={start.error}
      onClose={onClose}
      onConfirm={() =>
        start.mutate(version || undefined, {
          onSuccess: (run) => {
            toast("Evaluation run started");
            onStarted(run);
          },
        })
      }
    >
      <p>
        A run reads every document of the test dataset with the local model. That takes a long time,
        usually tens of minutes, and the app is slower for everyone until it ends.
      </p>
      <p>You can leave this page; the run goes on and its figures appear here.</p>
      {datasets.data && datasets.data.length > 1 && (
        <Select
          label="Dataset"
          value={version}
          onChange={(event) => setVersion(event.target.value)}
        >
          <option value="">Newest</option>
          {datasets.data.map((dataset) => (
            <option key={dataset.version} value={dataset.version} disabled={!dataset.available}>
              {`${dataset.version}, ${dataset.documents} documents${dataset.available ? "" : " (missing)"}`}
            </option>
          ))}
        </Select>
      )}
      {datasets.data && available.length === 0 && (
        <p className="text-warn">
          The test dataset is not on this computer. Generate it with evaluation/generate_dataset.py
          first.
        </p>
      )}
    </ConfirmDialog>
  );
}
