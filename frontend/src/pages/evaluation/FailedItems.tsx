import { useState } from "react";
import { failedOutcomes, useEvalItems } from "../../api/reporting";
import type { EvalItem } from "../../api/types";
import { DataTable, type Column } from "../../components/DataTable";
import { Select } from "../../components/Field";
import { FilterBar } from "../../components/FilterBar";
import { QueryList } from "../../components/QueryList";
import { metricGroups, outcomes } from "./metrics";

const missing = <span className="text-muted italic">none</span>;

const columns: Column<EvalItem>[] = [
  {
    header: "Item",
    card: "title",
    cell: (item) => <span className="wrap-anywhere">{item.item_key}</span>,
  },
  { header: "Metric", cell: (item) => metricGroups[item.metric_group] ?? item.metric_group },
  {
    header: "Expected",
    cell: (item) => <span className="wrap-anywhere">{item.expected ?? missing}</span>,
  },
  {
    header: "AI result",
    cell: (item) => <span className="wrap-anywhere">{item.actual ?? missing}</span>,
  },
  { header: "Outcome", cell: (item) => outcomes[item.outcome] ?? item.outcome },
];

/** What the AI got wrong in one run. Its own page and filter: the address holds the run. */
export function FailedItems({ runId }: { runId: number }) {
  const [metric, setMetric] = useState("");
  const [page, setPage] = useState(1);
  const query = useEvalItems(runId, {
    page,
    metric_group: metric || undefined,
    outcome: failedOutcomes,
  });

  return (
    <section aria-labelledby="failed-items" className="flex flex-col gap-3">
      <div>
        <h2 id="failed-items" className="text-lg font-semibold">
          What the AI got wrong
        </h2>
        <p className="text-sm text-muted">
          Each row compares the right answer from the dataset with what the AI produced, before any
          correction by a person.
        </p>
      </div>
      <FilterBar>
        <Select
          label="Metric"
          value={metric}
          onChange={(event) => {
            setMetric(event.target.value);
            setPage(1);
          }}
          className="col-span-2 md:w-64"
        >
          <option value="">All</option>
          {Object.entries(metricGroups).map(([key, text]) => (
            <option key={key} value={key}>
              {text}
            </option>
          ))}
        </Select>
      </FilterBar>
      <QueryList
        what="failed items"
        query={query}
        page={page}
        onPage={setPage}
        filtered={metric !== ""}
        emptyTitle="Nothing went wrong"
        empty="The AI got every compared value of this run right."
      >
        {(items, stale) => (
          <DataTable
            caption="Items the AI got wrong, expected and actual values"
            columns={columns}
            rows={items}
            rowKey={(item) => item.id}
            stale={stale}
          />
        )}
      </QueryList>
    </section>
  );
}
