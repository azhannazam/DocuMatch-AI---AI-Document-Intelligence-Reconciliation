import { Plus, X } from "lucide-react";
import { useRef } from "react";
import { Button } from "../../components/Button";
import { iconButtonClass } from "../../components/buttonStyles";
import { cx } from "../../components/cx";
import { control } from "../../components/Field";
import { useIsPhone } from "../../hooks/useMediaQuery";
import { lineErrorKey, type DraftLine, type LineColumn } from "./draft";

const columns: { key: LineColumn; label: string; width: string; numeric: boolean }[] = [
  { key: "description", label: "Description", width: "", numeric: false },
  { key: "quantity", label: "Quantity", width: "w-20", numeric: true },
  { key: "unit_price", label: "Unit price", width: "w-24", numeric: true },
  { key: "amount", label: "Amount", width: "w-26", numeric: true },
];

type LineItemsProps = {
  lines: DraftLine[];
  dirty: boolean;
  readOnly: boolean;
  /** Said when there are no rows. */
  empty: string;
  errors: Record<string, string>;
  onChange: (lines: DraftLine[]) => void;
};

export function LineItems({ lines, dirty, readOnly, empty, errors, onChange }: LineItemsProps) {
  const isPhone = useIsPhone();
  const added = useRef(0);
  const listRef = useRef<HTMLDivElement>(null);

  const add = () => {
    added.current += 1;
    const key = `new-${added.current}-${lines.length}`;
    onChange([...lines, { key, description: "", quantity: "", unit_price: "", amount: "" }]);
    // The new row exists after the next paint.
    requestAnimationFrame(() => document.getElementById(`${key}.description`)?.focus());
  };
  const remove = (key: string) => {
    onChange(lines.filter((line) => line.key !== key));
    listRef.current?.focus();
  };

  const cell = (line: DraftLine, index: number, column: (typeof columns)[number]) => {
    const id = lineErrorKey(line, column.key);
    const error = errors[id];
    return (
      <>
        <input
          id={id}
          aria-label={`${column.label}, line ${index + 1}`}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? `${id}-error` : undefined}
          inputMode={column.numeric ? "decimal" : undefined}
          autoComplete="off"
          maxLength={column.numeric ? 20 : 500}
          value={line[column.key]}
          readOnly={readOnly}
          onChange={(event) =>
            onChange(
              lines.map((other) =>
                other.key === line.key ? { ...other, [column.key]: event.target.value } : other,
              ),
            )
          }
          className={cx(
            control,
            "md:px-2",
            column.numeric && "text-right",
            error ? "border-bad" : readOnly ? "border-line bg-canvas" : "border-line-strong",
          )}
        />
        {error && (
          <p id={`${id}-error`} className="mt-1 text-left text-sm text-bad">
            {error}
          </p>
        )}
      </>
    );
  };
  const removeButton = (line: DraftLine, index: number) => (
    <button
      type="button"
      aria-label={`Remove line ${index + 1}`}
      title="Remove line"
      onClick={() => remove(line.key)}
      className={iconButtonClass}
    >
      <X aria-hidden className="size-4" />
    </button>
  );

  return (
    <section aria-labelledby="line-items" className="flex min-w-0 flex-col gap-2">
      <div className="flex items-baseline justify-between gap-3">
        <h2 id="line-items" className="text-lg font-semibold">
          Line items
        </h2>
        {dirty && <span className="text-sm font-medium text-info">Not saved</span>}
      </div>
      <div ref={listRef} tabIndex={-1} className="outline-none">
        {lines.length === 0 && <p className="text-muted">{empty}</p>}
        {lines.length > 0 && isPhone && (
          <ul aria-label="Line items" className="flex flex-col gap-3">
            {lines.map((line, index) => (
              <li key={line.key} className="rounded-lg border border-line bg-surface p-3">
                <div className="mb-1 flex items-center justify-between">
                  <p className="font-semibold">Line {index + 1}</p>
                  {!readOnly && <div className="-my-1.5 -mr-2">{removeButton(line, index)}</div>}
                </div>
                <div className="grid grid-cols-2 gap-2.5">
                  {columns.map((column) => (
                    <div
                      key={column.key}
                      className={cx(
                        "min-w-0",
                        (column.key === "description" || column.key === "amount") && "col-span-2",
                      )}
                    >
                      <span aria-hidden className="text-sm text-muted">
                        {column.label}
                      </span>
                      {cell(line, index, column)}
                    </div>
                  ))}
                </div>
              </li>
            ))}
          </ul>
        )}
        {lines.length > 0 && !isPhone && (
          <table className="w-full border-collapse text-left">
            <caption className="sr-only">Line items</caption>
            <thead>
              <tr className="text-sm text-muted">
                {columns.map((column) => (
                  <th
                    key={column.key}
                    scope="col"
                    className={cx(
                      "pr-1.5 pb-1 font-medium",
                      column.width,
                      column.numeric && "text-right",
                    )}
                  >
                    {column.label}
                  </th>
                ))}
                {!readOnly && (
                  <th scope="col" className="w-9">
                    <span className="sr-only">Remove</span>
                  </th>
                )}
              </tr>
            </thead>
            <tbody>
              {lines.map((line, index) => (
                <tr key={line.key} className="align-top">
                  {columns.map((column) => (
                    <td key={column.key} className="pr-1.5 pb-1.5">
                      {cell(line, index, column)}
                    </td>
                  ))}
                  {!readOnly && <td>{removeButton(line, index)}</td>}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      {!readOnly && (
        <Button onClick={add} className="self-start">
          <Plus aria-hidden className="size-4" />
          Add line
        </Button>
      )}
    </section>
  );
}
