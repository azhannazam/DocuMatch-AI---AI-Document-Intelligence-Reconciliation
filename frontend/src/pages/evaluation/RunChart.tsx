import type { EvalRun } from "../../api/types";
import { cx } from "../../components/cx";
import { formatDateTime } from "../../lib/format";
import { formatPercent, headline, type MetricDefinition } from "./metrics";

/** Enough bars to compare, few enough to read on a phone. */
const MAX_RUNS = 10;

type RunChartProps = { runs: EvalRun[]; selectedId: number };

/**
 * One small bar chart per headline figure, oldest run at the top. Plain HTML and CSS: every bar has
 * its value written beside it, and the same numbers are in a table below for screen readers.
 */
export function RunChart({ runs, selectedId }: RunChartProps) {
  // Runs arrive newest first; only finished runs have figures.
  const shown = runs
    .filter((run) => run.status === "SUCCEEDED" && run.metrics)
    .slice(0, MAX_RUNS)
    .reverse();
  if (shown.length === 0) return null;

  return (
    <section aria-labelledby="across-runs" className="flex flex-col gap-3">
      <div>
        <h2 id="across-runs" className="text-lg font-semibold">
          Across runs
        </h2>
        <p className="text-sm text-muted">
          {shown.length === 1
            ? "Only one run has finished. Later runs appear here beside it."
            : `The last ${shown.length} finished runs, oldest first. The chosen run is marked.`}
        </p>
      </div>
      <div aria-hidden className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {headline.map((definition) => (
          <Bars key={definition.key} definition={definition} runs={shown} selectedId={selectedId} />
        ))}
      </div>
      <details className="rounded-lg border border-line bg-surface">
        <summary className="cursor-pointer px-4 py-2.5 font-medium text-accent max-md:py-3">
          Show these figures as a table
        </summary>
        <div
          role="region"
          aria-label="Headline figures by run"
          // Scrolls sideways when narrow, and needs focus for the arrow keys then.
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
          tabIndex={0}
          className="overflow-x-auto border-t border-line"
        >
          <table className="w-full border-collapse text-left text-sm">
            <caption className="sr-only">Headline figures of the last finished runs</caption>
            <thead>
              <tr className="border-b border-line-strong text-muted">
                <th scope="col" className="px-3 py-2 font-medium first:pl-4">
                  Run
                </th>
                {headline.map((definition) => (
                  <th key={definition.key} scope="col" className="px-3 py-2 text-right font-medium">
                    {definition.title}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {shown.map((run) => (
                <tr key={run.id} className="border-b border-line last:border-b-0">
                  <th scope="row" className="px-3 py-2 font-normal whitespace-nowrap first:pl-4">
                    #{run.id}, {formatDateTime(run.started_at)}
                    {run.id === selectedId && " (chosen)"}
                  </th>
                  {headline.map((definition) => (
                    <td key={definition.key} className="px-3 py-2 text-right tabular-nums">
                      {valueText(definition, run)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}

function valueOf(definition: MetricDefinition, run: EvalRun): number | null {
  return run.metrics ? (definition.read(run.metrics)?.value ?? null) : null;
}

function valueText(definition: MetricDefinition, run: EvalRun): string {
  const value = valueOf(definition, run);
  return value === null ? "Not measured" : formatPercent(value);
}

type BarsProps = { definition: MetricDefinition; runs: EvalRun[]; selectedId: number };

function Bars({ definition, runs, selectedId }: BarsProps) {
  return (
    <figure className="flex min-w-0 flex-col gap-2 rounded-lg border border-line bg-surface px-4 py-3">
      <figcaption className="text-sm font-medium">
        {definition.title}
        {definition.lowerIsBetter && (
          <span className="font-normal text-muted"> (lower is better)</span>
        )}
      </figcaption>
      <ol className="flex flex-col gap-1.5">
        {runs.map((run) => {
          const value = valueOf(definition, run);
          const chosen = run.id === selectedId;
          return (
            <li
              key={run.id}
              title={`Run #${run.id}: ${valueText(definition, run)}`}
              className="grid grid-cols-[3.25rem_1fr_4.25rem] items-center gap-2 text-sm"
            >
              <span className={cx("tabular-nums", chosen ? "font-semibold" : "text-muted")}>
                #{run.id}
                {chosen && "\u00a0◂"}
              </span>
              {/* The track is the whole 0–100 % scale, so bars of different charts compare. */}
              <span className="h-2.5 overflow-hidden rounded-full bg-sunken">
                {value !== null && (
                  <span
                    className={cx(
                      "block h-full rounded-full",
                      chosen ? "bg-accent" : "bg-line-strong",
                    )}
                    style={{ width: `${Math.max(0, Math.min(1, value)) * 100}%` }}
                  />
                )}
              </span>
              <span
                className={cx(
                  "text-right tabular-nums",
                  value === null && "text-xs text-muted",
                  chosen && "font-semibold",
                )}
              >
                {value === null ? "Not measured" : formatPercent(value)}
              </span>
            </li>
          );
        })}
      </ol>
    </figure>
  );
}
