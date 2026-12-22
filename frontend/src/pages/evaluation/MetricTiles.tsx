import type { EvalMetrics } from "../../api/types";
import { plural } from "../../lib/format";
import { docStatus } from "../../lib/labels";
import { formatPercent, type Figure, type MetricDefinition } from "./metrics";

type MetricTilesProps = {
  label: string;
  definitions: MetricDefinition[];
  metrics: Partial<EvalMetrics>;
};

/** One tile per figure: the percentage and what it was counted from, or "Not measured". */
export function MetricTiles({ label, definitions, metrics }: MetricTilesProps) {
  return (
    <ul aria-label={label} className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
      {definitions.map((definition) => (
        <Tile key={definition.key} definition={definition} metrics={metrics} />
      ))}
    </ul>
  );
}

function Tile({
  definition,
  metrics,
}: {
  definition: MetricDefinition;
  metrics: Partial<EvalMetrics>;
}) {
  const figure = definition.read(metrics);
  return (
    <li className="flex min-w-0 flex-col gap-0.5 rounded-lg border border-line bg-surface px-4 py-3">
      <h3 className="text-sm text-muted">{definition.title}</h3>
      <Value figure={figure} definition={definition} />
      {definition.key === "matching" && metrics.matching && (
        <AutoMatches matching={metrics.matching} />
      )}
      {definition.key === "human_review" && metrics.human_review && (
        <ByStatus counts={metrics.human_review.by_status} />
      )}
    </li>
  );
}

function Value({ figure, definition }: { figure: Figure | null; definition: MetricDefinition }) {
  // Nothing to count is not 0 % or 100 %: no number is shown at all (FR-EV-4).
  if (figure?.value === null || figure === null) {
    return (
      <>
        <p className="text-lg font-semibold">Not measured</p>
        <p className="text-sm text-muted">This run had nothing to count for it.</p>
      </>
    );
  }
  return (
    <>
      <p className="text-xl font-semibold tabular-nums">{formatPercent(figure.value)}</p>
      <p className="text-sm wrap-anywhere text-muted">
        {definition.counts(figure)}
        {definition.lowerIsBetter && " (lower is better)"}
      </p>
    </>
  );
}

function AutoMatches({ matching }: { matching: EvalMetrics["matching"] }) {
  const { auto_precision: precision, auto_pairs: pairs, wrong_auto_pairs: wrong } = matching;
  const mixups = matching.duplicate_mixups ?? 0;
  return (
    <dl className="mt-1.5 flex flex-col gap-0.5 border-t border-line pt-1.5 text-sm">
      <div className="flex justify-between gap-3">
        <dt className="text-muted">Auto-match precision</dt>
        <dd className="text-right font-medium tabular-nums">
          {precision === null ? "Not measured" : formatPercent(precision)}
        </dd>
      </div>
      <div className="flex justify-between gap-3">
        <dt className="text-muted">Wrong auto-matches</dt>
        <dd className="text-right font-medium tabular-nums">
          {pairs === 0 ? "No auto-matches" : `${wrong} of ${plural(pairs, "pair")}`}
        </dd>
      </div>
      {mixups > 0 && (
        <div className="flex justify-between gap-3">
          {/* Exact copies cannot be told apart, so a payment given to the other copy is two errors. */}
          <dt className="text-muted">Errors from a duplicate's copy</dt>
          <dd className="text-right font-medium tabular-nums">{mixups}</dd>
        </div>
      )}
    </dl>
  );
}

function ByStatus({ counts }: { counts: Record<string, number> }) {
  const rows = Object.entries(counts).filter(([, count]) => count > 0);
  if (rows.length === 0) return null;
  return (
    <dl className="mt-1.5 flex flex-col gap-0.5 border-t border-line pt-1.5 text-sm">
      {rows.map(([status, count]) => (
        <div key={status} className="flex justify-between gap-3">
          <dt className="text-muted">
            {status in docStatus ? docStatus[status as keyof typeof docStatus].text : status}
          </dt>
          <dd className="text-right font-medium tabular-nums">{count}</dd>
        </div>
      ))}
    </dl>
  );
}
