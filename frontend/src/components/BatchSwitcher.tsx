import { Check, ChevronsUpDown } from "lucide-react";
import { useCallback, useState } from "react";
import { Link } from "react-router";
import { errorMessage } from "../api/client";
import { useBatch, useBatches } from "../api/hooks";
import { cx } from "./cx";
import { SearchField } from "./FilterBar";
import { useCurrentBatch } from "./navigation";
import { usePopover } from "./usePopover";

const itemClass =
  "flex min-h-10 items-center gap-2 rounded-md px-2.5 hover:bg-sunken max-md:min-h-11";

/** Moves to the same page of another batch. */
export function BatchSwitcher() {
  const current = useCurrentBatch();
  const { data: batch } = useBatch(current?.id);
  const { open, setOpen, rootRef, triggerRef, panelId } = usePopover();
  const label = batch?.name ?? "Go to batch";

  return (
    <div ref={rootRef} className="relative min-w-0">
      <button
        ref={triggerRef}
        type="button"
        aria-label={batch ? `Switch batch, now in ${batch.name}` : "Go to batch"}
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen(!open)}
        className="flex min-h-9 max-w-full items-center gap-2 rounded-md border border-line px-3 hover:bg-sunken max-md:min-h-11 pointer-coarse:min-h-11"
      >
        <span className="max-w-72 truncate">{label}</span>
        <ChevronsUpDown aria-hidden className="size-4 shrink-0 text-muted" />
      </button>
      <div
        id={panelId}
        hidden={!open}
        className="absolute top-full left-0 z-40 mt-1 w-80 rounded-lg border border-line bg-surface p-3 shadow-float max-md:fixed max-md:inset-x-4 max-md:top-16 max-md:w-auto"
      >
        {open && (
          <SwitcherPanel
            currentId={current?.id}
            section={current?.section ?? ""}
            onChoose={() => setOpen(false)}
          />
        )}
      </div>
    </div>
  );
}

type SwitcherPanelProps = { currentId?: number; section: string; onChoose: () => void };

function SwitcherPanel({ currentId, section, onChoose }: SwitcherPanelProps) {
  const [query, setQuery] = useState("");
  const search = useCallback((value: string) => setQuery(value), []);
  const { data, error } = useBatches({ page: 1, q: query });

  return (
    <>
      <SearchField label="Find a batch" value={query} onSearch={search} />
      <ul className="mt-2 max-h-72 overflow-y-auto">
        {data?.items.map((batch) => (
          <li key={batch.id}>
            <Link
              to={`/batches/${batch.id}${section ? `/${section}` : ""}`}
              onClick={onChoose}
              aria-current={batch.id === currentId ? "true" : undefined}
              className={cx(itemClass, batch.id === currentId && "font-semibold")}
            >
              <span className="min-w-0 flex-1 truncate">{batch.name}</span>
              {batch.id === currentId && (
                <Check aria-hidden className="size-4 shrink-0 text-accent" />
              )}
            </Link>
          </li>
        ))}
      </ul>
      {error && <p className="py-2 text-bad">{errorMessage(error)}</p>}
      {data?.items.length === 0 && <p className="py-2 text-muted">No batches found.</p>}
      <div className="mt-1 border-t border-line pt-1">
        <Link to="/batches" onClick={onChoose} className={cx(itemClass, "text-accent")}>
          All batches
        </Link>
      </div>
    </>
  );
}
