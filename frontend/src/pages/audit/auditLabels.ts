import type { ActorType } from "../../api/types";

export const actorTypes: Record<ActorType, string> = {
  USER: "Person",
  SYSTEM: "System",
  AI: "AI",
};

/** "EXPORT_REQUESTED" becomes "Export requested". Unknown future actions still read well. */
export function humanize(code: string): string {
  const words = code.replaceAll("_", " ").trim().toLowerCase();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** Where an entity can be seen, when the app has a page for it. */
export function entityLink(
  type: string,
  id: number | null,
  batchId: number | null,
): string | undefined {
  if (id === null) return undefined;
  switch (type.toLowerCase()) {
    case "batch":
      return `/batches/${id}`;
    case "document":
      return `/documents/${id}`;
    case "exception":
      return `/exceptions/${id}`;
    case "export":
      return batchId === null ? undefined : `/batches/${batchId}/exports`;
    case "eval_run":
      return `/evaluation?run=${id}`;
    default:
      return undefined;
  }
}

export type DiffRow = { key: string; before: unknown; after: unknown; changed: boolean };

/** Every key of either side, changed ones first, each group in alphabetical order. */
export function diff(
  before: Record<string, unknown> | null,
  after: Record<string, unknown> | null,
): DiffRow[] {
  const keys = [...new Set([...Object.keys(before ?? {}), ...Object.keys(after ?? {})])].sort();
  const rows = keys.map((key) => {
    const old = before?.[key];
    const now = after?.[key];
    return { key, before: old, after: now, changed: JSON.stringify(old) !== JSON.stringify(now) };
  });
  return [...rows.filter((row) => row.changed), ...rows.filter((row) => !row.changed)];
}

/** A value from an entry as text. `undefined` means the side does not have the key. */
export function showValue(value: unknown): string | null {
  if (value === undefined || value === null || value === "") return null;
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}
