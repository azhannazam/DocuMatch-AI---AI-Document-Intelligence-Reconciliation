import { Link } from "react-router";
import type { ExceptionRow } from "../../api/types";
import { cx } from "../../components/cx";
import { ExceptionStatusChip, SeverityChip } from "../../components/StatusChip";
import { formatDateTime } from "../../lib/format";
import { exceptionText, severity } from "../../lib/reviewLabels";

type Group = { key: string; title: string; rows: ExceptionRow[] };

/** Open exceptions by priority, then the decided ones. The server sends them in this order. */
export function groupExceptions(rows: ExceptionRow[]): Group[] {
  const groups: Group[] = [];
  for (const row of rows) {
    const key = row.status === "OPEN" ? row.severity : "DECIDED";
    const title = key === "DECIDED" ? "Decided or resolved" : `${severity[key].text} priority`;
    const last = groups.at(-1);
    if (last?.key === key) last.rows.push(row);
    else groups.push({ key, title, rows: [row] });
  }
  return groups;
}

type ExceptionGroupsProps = {
  rows: ExceptionRow[];
  stale: boolean;
  selectable: boolean;
  chosen: ReadonlySet<number>;
  onChoose: (chosen: ReadonlySet<number>) => void;
};

export function ExceptionGroups({
  rows,
  stale,
  selectable,
  chosen,
  onChoose,
}: ExceptionGroupsProps) {
  const open = rows.filter((row) => row.status === "OPEN");
  const all = selectable && open.length > 0 && open.every((row) => chosen.has(row.id));
  const toggle = (ids: number[], on: boolean) => {
    const next = new Set(chosen);
    for (const id of ids) {
      if (on) next.add(id);
      else next.delete(id);
    }
    onChoose(next);
  };
  return (
    <div aria-busy={stale} className={cx("flex flex-col gap-5", stale && "opacity-60")}>
      {selectable && open.length > 1 && (
        <label className="flex min-h-11 items-center gap-2.5 self-start">
          <input
            type="checkbox"
            checked={all}
            onChange={(event) =>
              toggle(
                open.map((row) => row.id),
                event.target.checked,
              )
            }
            className="size-4.5 accent-accent"
          />
          Choose all {open.length} open exceptions on this page
        </label>
      )}
      {groupExceptions(rows).map((group) => (
        <section
          key={group.key}
          aria-labelledby={`group-${group.key}`}
          className="flex flex-col gap-2"
        >
          <h2 id={`group-${group.key}`} className="font-semibold">
            {group.title} <span className="font-normal text-muted">({group.rows.length})</span>
          </h2>
          <ul className="flex flex-col gap-2">
            {group.rows.map((row) => (
              <ExceptionItem
                key={row.id}
                row={row}
                selectable={selectable && row.status === "OPEN"}
                chosen={chosen.has(row.id)}
                onChoose={(on) => toggle([row.id], on)}
              />
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

type ItemProps = {
  row: ExceptionRow;
  selectable: boolean;
  chosen: boolean;
  onChoose: (on: boolean) => void;
};

function ExceptionItem({ row, selectable, chosen, onChoose }: ItemProps) {
  const title = exceptionText(row.exception_type).title;
  return (
    <li
      data-review-item={row.id}
      className={cx(
        "flex items-start gap-3 rounded-lg border bg-surface px-3 py-2.5",
        chosen ? "border-accent bg-accent-soft" : "border-line",
      )}
    >
      {selectable && (
        <input
          type="checkbox"
          checked={chosen}
          aria-label={`Choose: ${title}, ${row.message}`}
          onChange={(event) => onChoose(event.target.checked)}
          className="mt-1 size-4.5 shrink-0 accent-accent max-md:mt-3.5"
        />
      )}
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
          <Link
            to={`/exceptions/${row.id}`}
            data-review-focus
            className="font-semibold wrap-anywhere text-accent underline-offset-2 hover:underline max-md:inline-flex max-md:min-h-11 max-md:items-center"
          >
            {title}
          </Link>
          <span className="flex flex-wrap gap-1.5">
            {row.status === "OPEN" ? (
              <SeverityChip value={row.severity} />
            ) : (
              <ExceptionStatusChip status={row.status} />
            )}
          </span>
        </div>
        <p className="wrap-anywhere">{row.message}</p>
        <p className="text-sm text-muted">
          Found {formatDateTime(row.created_at)}
          {row.resolved_by && ` · decided by ${row.resolved_by.display_name}`}
        </p>
      </div>
    </li>
  );
}
