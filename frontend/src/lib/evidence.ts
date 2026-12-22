import { formatAmount, formatDate } from "./format";
import { fieldLabel } from "./labels";
import { fromMinor } from "./money";

/**
 * The facts an exception was found on, for people. The server sends them as plain JSON values, so
 * ids are left out (the records are shown in full), and amounts in minor units are written as money.
 */
export function describeEvidence(
  evidence: Record<string, unknown>,
): { label: string; value: string }[] {
  const keys = Object.keys(evidence);
  return keys.flatMap((key) => {
    const value = evidence[key];
    if (value === null || value === undefined || value === "") return [];
    if (key === "id" || key.endsWith("_id") || key.endsWith("_ids")) return [];
    if (key.endsWith("_minor")) {
      // The same amount as text is shown instead.
      if (keys.includes(key.slice(0, -"_minor".length))) return [];
      if (typeof value !== "number") return [];
      return [
        { label: labelOf(key.slice(0, -"_minor".length)), value: formatAmount(fromMinor(value)) },
      ];
    }
    return [{ label: labelOf(key), value: text(key, value) }];
  });
}

function labelOf(key: string): string {
  const known = fieldLabel(key);
  if (known.text !== key.replaceAll("_", " ")) return known.text;
  const words = key.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function text(key: string, value: unknown): string {
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return String(value);
  if (typeof value === "string") {
    if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return formatDate(value);
    if (/^-?\d+\.\d{2}$/.test(value) && /amount|total|sum|difference|balance|tax/.test(key)) {
      return formatAmount(value);
    }
    return value;
  }
  if (Array.isArray(value)) return value.map((item) => text(key, item)).join(", ");
  return JSON.stringify(value);
}
