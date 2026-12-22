import type { ReactNode } from "react";
import { useIsPhone } from "../hooks/useMediaQuery";
import { cx } from "./cx";

export type Column<T> = {
  header: string;
  cell: (row: T) => ReactNode;
  align?: "right";
  /** Place on a phone card: the title, the corner beside it, or a labelled line (default). */
  card?: "title" | "corner";
  /** Leaves this column out of narrower tables. Phone cards always show it. */
  hideBelow?: "lg" | "xl";
};

type DataTableProps<T> = {
  /** Names the table for screen readers. */
  caption: string;
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T) => string | number;
  /** Buttons at the end of each row. */
  actions?: (row: T) => ReactNode;
  /** True while a newer result is loading and these rows are the previous ones. */
  stale?: boolean;
};

/** A table from tablet width up, and a list of cards on phones. */
export function DataTable<T>(props: DataTableProps<T>) {
  return useIsPhone() ? <CardList {...props} /> : <Table {...props} />;
}

function CardList<T>({ caption, columns, rows, rowKey, actions, stale }: DataTableProps<T>) {
  const placed = (place: Column<T>["card"]) => columns.filter((column) => column.card === place);
  return (
    <ul
      aria-label={caption}
      aria-busy={stale}
      className={cx("flex flex-col gap-2.5", stale && "opacity-60")}
    >
      {rows.map((row) => (
        <li key={rowKey(row)} className="rounded-lg border border-line bg-surface px-3.5 py-3">
          <div className="flex items-center justify-between gap-3">
            {placed("title").map((column) => (
              <div key={column.header} className="min-w-0 flex-1 font-semibold wrap-anywhere">
                {column.cell(row)}
              </div>
            ))}
            {placed("corner").map((column) => (
              <div key={column.header}>{column.cell(row)}</div>
            ))}
          </div>
          <dl className="mt-1.5 flex flex-col gap-0.5 text-sm">
            {placed(undefined).map((column) => (
              <div key={column.header} className="flex items-baseline justify-between gap-4">
                <dt className="shrink-0 text-muted">{column.header}</dt>
                <dd className="min-w-0 text-right wrap-anywhere">{column.cell(row)}</dd>
              </div>
            ))}
          </dl>
          {actions && (
            <div className="mt-2 -mb-1.5 flex flex-wrap justify-end gap-1 border-t border-line pt-1 empty:hidden">
              {actions(row)}
            </div>
          )}
        </li>
      ))}
    </ul>
  );
}

function Table<T>({ caption, columns, rows, rowKey, actions, stale }: DataTableProps<T>) {
  const cell = (column: Column<T>) =>
    cx(
      "px-3 first:pl-4 last:pr-4",
      column.align === "right" && "text-right",
      column.hideBelow === "lg" && "max-lg:hidden",
      column.hideBelow === "xl" && "max-xl:hidden",
    );
  return (
    <div className="overflow-x-auto rounded-lg border border-line bg-surface">
      <table
        aria-busy={stale}
        className={cx("w-full border-collapse text-left", stale && "opacity-60")}
      >
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr className="border-b border-line-strong text-sm text-muted">
            {columns.map((column) => (
              <th
                key={column.header}
                scope="col"
                className={cx("py-2 font-medium whitespace-nowrap", cell(column))}
              >
                {column.header}
              </th>
            ))}
            {actions && (
              <th scope="col">
                <span className="sr-only">Actions</span>
              </th>
            )}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={rowKey(row)} className="border-b border-line last:border-b-0 hover:bg-canvas">
              {columns.map((column) => (
                <td key={column.header} className={cx("py-2", cell(column))}>
                  {column.cell(row)}
                </td>
              ))}
              {actions && (
                <td className="w-0 py-1 pr-2.5">
                  <div className="flex justify-end">{actions(row)}</div>
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
