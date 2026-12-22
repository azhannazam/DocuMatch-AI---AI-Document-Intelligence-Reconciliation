import { ChevronDown } from "lucide-react";
import { useId, useState } from "react";
import { Link } from "react-router";
import type { AuditEntry } from "../../api/types";
import { cx } from "../../components/cx";
import { StatusChip } from "../../components/StatusChip";
import { formatDateTime } from "../../lib/format";
import { actorTypes, diff, entityLink, humanize, showValue } from "./auditLabels";

const SHORT_HASH = 12;
// At least 44 px tall on phones, so that a finger can hit it; inline text on larger screens.
const linkClass =
  "text-accent underline underline-offset-2 hover:no-underline max-md:inline-flex max-md:min-h-11 max-md:items-center";

/** One entry of the timeline: a summary line, and its detail on demand. */
export function AuditEntryItem({ entry }: { entry: AuditEntry }) {
  const [open, setOpen] = useState(false);
  const detailId = useId();
  // A batch id without a name: the batch was deleted, and with it everything that belonged to it.
  const batchDeleted = entry.batch_id !== null && entry.batch_name === null;
  const deletedBatch = `Batch #${entry.batch_id} (deleted)`;
  const isTheBatch =
    entry.entity_type.toLowerCase() === "batch" && entry.entity_id === entry.batch_id;
  const entity =
    batchDeleted && isTheBatch
      ? deletedBatch
      : `${humanize(entry.entity_type)}${entry.entity_id === null ? "" : ` #${entry.entity_id}`}`;
  const entityTo = batchDeleted
    ? undefined
    : entityLink(entry.entity_type, entry.entity_id, entry.batch_id);

  return (
    <li className="rounded-lg border border-line bg-surface">
      <div className="flex flex-col gap-1.5 px-3.5 py-3 md:flex-row md:items-start md:gap-4 md:px-4">
        <time
          dateTime={entry.occurred_at}
          className="shrink-0 text-sm text-muted tabular-nums md:w-40 md:pt-0.5"
        >
          {formatDateTime(entry.occurred_at)}
        </time>
        <div className="flex min-w-0 flex-1 flex-col gap-1">
          <p className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="font-semibold wrap-anywhere">{humanize(entry.action)}</span>
            <span className="text-sm text-muted">#{entry.id}</span>
          </p>
          <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
            {entry.actor ? (
              <>
                <StatusChip tone={entry.actor_type === "AI" ? "info" : "neutral"}>
                  {actorTypes[entry.actor_type]}
                </StatusChip>
                <span className="wrap-anywhere">{entry.actor.display_name}</span>
              </>
            ) : (
              // Without a name, the kind is the actor: "System · Matching run #2", not a badge
              // followed by an empty slot.
              <span>{actorTypes[entry.actor_type]}</span>
            )}
            <span aria-hidden className="text-muted">
              ·
            </span>
            {entityTo ? (
              <Link to={entityTo} className={linkClass}>
                {entity}
              </Link>
            ) : (
              <span>{entity}</span>
            )}
            {entry.batch_id !== null && !(batchDeleted && isTheBatch) && (
              // The dot goes with the batch, so a wrapped line never ends with it. On phones the
              // batch has a line of its own, and needs no dot.
              <span className="inline-flex min-w-0 items-center gap-x-2 max-md:basis-full">
                <span aria-hidden className="text-muted max-md:hidden">
                  ·
                </span>
                {entry.batch_name ? (
                  <Link
                    to={`/batches/${entry.batch_id}`}
                    className={cx(linkClass, "min-w-0 wrap-anywhere")}
                  >
                    {entry.batch_name}
                  </Link>
                ) : (
                  <span className="text-muted">{deletedBatch}</span>
                )}
              </span>
            )}
          </p>
        </div>
        <button
          type="button"
          aria-expanded={open}
          aria-controls={detailId}
          onClick={() => setOpen(!open)}
          className="inline-flex min-h-9 shrink-0 items-center gap-1.5 self-start rounded-md px-2 text-accent hover:bg-sunken max-md:-ml-2 max-md:min-h-11"
        >
          {open ? "Hide details" : "Show details"}
          <span className="sr-only"> of entry #{entry.id}</span>
          <ChevronDown aria-hidden className={cx("size-4", open && "rotate-180")} />
        </button>
      </div>
      <div id={detailId} hidden={!open}>
        {open && <EntryDetail entry={entry} />}
      </div>
    </li>
  );
}

function EntryDetail({ entry }: { entry: AuditEntry }) {
  return (
    <div className="flex flex-col gap-4 border-t border-line px-3.5 py-3 md:px-4">
      <Changes entry={entry} />
      {entry.metadata && Object.keys(entry.metadata).length > 0 && (
        <section className="flex flex-col gap-1">
          <h3 className="font-semibold">More information</h3>
          <dl className="grid gap-x-4 gap-y-0.5 text-sm sm:grid-cols-[minmax(8rem,auto)_1fr]">
            {Object.entries(entry.metadata).map(([key, value]) => (
              <div key={key} className="contents">
                <dt className="wrap-anywhere text-muted">{key}</dt>
                <dd className="wrap-anywhere max-sm:mb-1">{showValue(value) ?? "–"}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}
      <Hashes entry={entry} />
    </div>
  );
}

function Changes({ entry }: { entry: AuditEntry }) {
  const rows = diff(entry.before, entry.after);
  if (rows.length === 0) {
    return <p className="text-muted">This entry records no values.</p>;
  }
  const changed = rows.filter((row) => row.changed).length;
  return (
    <section className="flex flex-col gap-1.5">
      <h3 className="font-semibold">
        Before and after{" "}
        <span className="font-normal text-muted">
          ({changed === 0 ? "nothing changed" : `${changed} changed`})
        </span>
      </h3>
      <div
        role="region"
        aria-label={`Before and after, entry #${entry.id}`}
        // Scrolls sideways when narrow, and needs focus for the arrow keys then.
        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
        tabIndex={0}
        className="overflow-x-auto rounded-md border border-line"
      >
        <table className="w-full table-fixed border-collapse text-left text-sm">
          <caption className="sr-only">Values before and after entry #{entry.id}</caption>
          <colgroup>
            <col className="w-[28%]" />
            <col />
            <col />
          </colgroup>
          <thead>
            <tr className="border-b border-line-strong text-muted">
              <th scope="col" className="px-2.5 py-1.5 font-medium">
                Field
              </th>
              <th scope="col" className="px-2.5 py-1.5 font-medium">
                Before
              </th>
              <th scope="col" className="px-2.5 py-1.5 font-medium">
                After
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr
                key={row.key}
                className={cx(
                  "border-b border-line align-top last:border-b-0",
                  row.changed && "bg-warn-soft",
                )}
              >
                <th scope="row" className="px-2.5 py-1.5 font-normal wrap-anywhere">
                  <span className={row.changed ? "font-semibold" : undefined}>{row.key}</span>
                  {row.changed && <span className="block text-xs text-warn">Changed</span>}
                </th>
                <Value value={row.before} />
                <Value value={row.after} />
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Value({ value }: { value: unknown }) {
  const text = showValue(value);
  return (
    <td className="px-2.5 py-1.5 wrap-anywhere">
      {text ?? <span className="text-muted italic">{value === undefined ? "–" : "empty"}</span>}
    </td>
  );
}

function Hashes({ entry }: { entry: AuditEntry }) {
  const [full, setFull] = useState(false);
  const shorten = (hash: string) => (full ? hash : `${hash.slice(0, SHORT_HASH)}…`);
  return (
    <section className="flex flex-col gap-1 text-sm">
      <h3 className="font-semibold">Chain</h3>
      <dl className="grid gap-x-4 gap-y-0.5 sm:grid-cols-[auto_1fr]">
        <dt className="text-muted">This entry&apos;s hash</dt>
        <dd className="font-mono break-all">{shorten(entry.entry_hash)}</dd>
        <dt className="text-muted">Previous entry&apos;s hash</dt>
        <dd className="font-mono break-all">{shorten(entry.prev_hash)}</dd>
      </dl>
      <button
        type="button"
        onClick={() => setFull(!full)}
        className="inline-flex min-h-9 items-center self-start rounded-md px-2 text-accent hover:bg-sunken max-md:-ml-2 max-md:min-h-11 md:-ml-2"
      >
        {full ? "Show short hashes" : "Show full hashes"}
      </button>
    </section>
  );
}
