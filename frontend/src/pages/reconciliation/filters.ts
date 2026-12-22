import type { MatchStatus, ReconciliationStatus } from "../../api/types";
import { toMinor } from "../../lib/money";

export const tabs = [
  { key: "matched", label: "Matched" },
  { key: "approval", label: "Needs approval" },
  { key: "invoices", label: "Unmatched invoices" },
  { key: "transactions", label: "Unmatched transactions" },
  { key: "rejected", label: "Rejected" },
] as const;
export type Tab = (typeof tabs)[number]["key"];

export const readTab = (params: URLSearchParams): Tab =>
  tabs.find(({ key }) => key === params.get("tab"))?.key ?? "matched";

/** Statuses a tab shows, and those a person can narrow it to. */
export const matchStatuses: Record<"matched" | "approval" | "rejected", MatchStatus[]> = {
  matched: ["AUTO_MATCHED", "APPROVED"],
  approval: ["SUGGESTED"],
  rejected: ["REJECTED"],
};
export const openStatuses: ReconciliationStatus[] = ["UNMATCHED", "PARTIALLY_MATCHED"];

/** Filters of FR-DA-4, as they can be sent. Anything in the address that is not valid is left out. */
export type ListFilters = {
  q: string;
  status: string;
  amount_min: string;
  amount_max: string;
  date_from: string;
  date_to: string;
  score_min: string;
  score_max: string;
};

export const filterNames: (keyof ListFilters)[] = [
  "q",
  "status",
  "amount_min",
  "amount_max",
  "date_from",
  "date_to",
  "score_min",
  "score_max",
];

const isDate = (text: string) =>
  /^\d{4}-\d{2}-\d{2}$/.test(text) && !Number.isNaN(Date.parse(`${text}T00:00:00Z`));

export const checkAmount = (text: string): string | null =>
  !text || toMinor(text) !== null ? null : "Enter an amount like 12.50.";

export const checkScore = (text: string): string | null =>
  !text || (/^\d{1,3}$/.test(text) && Number(text) <= 100) ? null : "Enter 0 to 100.";

export function readFilters(params: URLSearchParams, allowedStatuses: readonly string[]) {
  const get = (name: string) => params.get(name)?.trim() ?? "";
  const filters: ListFilters = {
    q: get("q").slice(0, 200),
    status: allowedStatuses.includes(get("status")) ? get("status") : "",
    amount_min: checkAmount(get("amount_min")) ? "" : get("amount_min"),
    amount_max: checkAmount(get("amount_max")) ? "" : get("amount_max"),
    date_from: isDate(get("date_from")) ? get("date_from") : "",
    date_to: isDate(get("date_to")) ? get("date_to") : "",
    score_min: checkScore(get("score_min")) ? "" : get("score_min"),
    score_max: checkScore(get("score_max")) ? "" : get("score_max"),
  };
  const set = filterNames.filter((name) => filters[name] !== "");
  return { filters, count: set.length, extra: set.filter((name) => name !== "q").length };
}

/** Why a range cannot match anything, or null. */
export function rangeProblem(filters: ListFilters): string | null {
  const { amount_min: low, amount_max: high } = filters;
  if (low && high && (toMinor(low) ?? 0) > (toMinor(high) ?? 0)) {
    return "The lowest amount is above the highest.";
  }
  if (filters.date_from && filters.date_to && filters.date_from > filters.date_to) {
    return "The first date is after the last.";
  }
  if (filters.score_min && filters.score_max && +filters.score_min > +filters.score_max) {
    return "The lowest score is above the highest.";
  }
  return null;
}

/** The query for the server: empty values are left out by the client. */
export function toQuery<S extends string>(filters: ListFilters, statuses: readonly S[]) {
  const { status, ...rest } = filters;
  const chosen = statuses.find((value) => value === status);
  return { ...rest, status: chosen ? [chosen] : statuses };
}
