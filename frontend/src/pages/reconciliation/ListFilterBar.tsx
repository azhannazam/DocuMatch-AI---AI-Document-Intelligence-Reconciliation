import { SlidersHorizontal } from "lucide-react";
import { useCallback, useId, useState } from "react";
import { useSearchParams } from "react-router";
import { Button } from "../../components/Button";
import { Select } from "../../components/Field";
import { FilterBar, FilterField } from "../../components/FilterBar";
import { useListParams } from "../../hooks/useListParams";
import { checkAmount, checkScore, rangeProblem, type ListFilters } from "./filters";

type ListFilterBarProps = {
  filters: ListFilters;
  /** How many filters besides the search are set. */
  extra: number;
  searchLabel: string;
  statuses?: { value: string; text: string }[];
  dateLabel: string;
  withScore?: boolean;
};

const half = "md:w-36";

/** Search, and the other filters of FR-DA-4 behind a button. All of them live in the address. */
export function ListFilterBar(props: ListFilterBarProps) {
  const { filters, extra, searchLabel, statuses, dateLabel, withScore = false } = props;
  const { setFilter } = useListParams();
  const [params, setParams] = useSearchParams();
  const [open, setOpen] = useState(extra > 0);
  const panelId = useId();
  const on = (name: keyof ListFilters) => (value: string) => setFilter(name, value);
  const search = useCallback((value: string) => setFilter("q", value), [setFilter]);
  const problem = rangeProblem(filters);
  const filtered = extra > 0 || filters.q !== "";
  const tab = params.get("tab");

  return (
    <div className="flex flex-col gap-3">
      <FilterBar>
        <FilterField
          label={searchLabel}
          value={filters.q}
          onSearch={search}
          className="col-span-2 md:w-96"
        />
        <Button
          aria-expanded={open}
          aria-controls={panelId}
          onClick={() => setOpen(!open)}
          className="max-md:col-span-1"
        >
          <SlidersHorizontal aria-hidden className="size-4" />
          {extra > 0 ? `Filters (${extra})` : "Filters"}
        </Button>
        {filtered && (
          <Button onClick={() => setParams(tab ? { tab } : {}, { replace: true })}>
            Clear filters
          </Button>
        )}
      </FilterBar>
      <div id={panelId} hidden={!open}>
        {open && (
          <div className="grid grid-cols-2 items-start gap-3 rounded-lg border border-line bg-surface p-3 md:flex md:flex-wrap">
            {statuses && (
              <Select
                label="Status"
                value={filters.status}
                onChange={(event) => setFilter("status", event.target.value)}
                className="col-span-2 md:w-48"
              >
                <option value="">All</option>
                {statuses.map(({ value, text }) => (
                  <option key={value} value={value}>
                    {text}
                  </option>
                ))}
              </Select>
            )}
            <FilterField
              type="text"
              inputMode="decimal"
              label="Amount from"
              value={filters.amount_min}
              check={checkAmount}
              onSearch={on("amount_min")}
              className={half}
            />
            <FilterField
              type="text"
              inputMode="decimal"
              label="Amount to"
              value={filters.amount_max}
              check={checkAmount}
              onSearch={on("amount_max")}
              className={half}
            />
            <FilterField
              type="date"
              label={`${dateLabel} from`}
              value={filters.date_from}
              onSearch={on("date_from")}
              className="md:w-44"
            />
            <FilterField
              type="date"
              label={`${dateLabel} to`}
              value={filters.date_to}
              onSearch={on("date_to")}
              className="md:w-44"
            />
            {withScore && (
              <>
                <FilterField
                  type="text"
                  inputMode="numeric"
                  label="Score from"
                  value={filters.score_min}
                  check={checkScore}
                  onSearch={on("score_min")}
                  className={half}
                />
                <FilterField
                  type="text"
                  inputMode="numeric"
                  label="Score to"
                  value={filters.score_max}
                  check={checkScore}
                  onSearch={on("score_max")}
                  className={half}
                />
              </>
            )}
            {problem && <p className="col-span-2 self-center text-sm text-warn">{problem}</p>}
          </div>
        )}
      </div>
    </div>
  );
}
