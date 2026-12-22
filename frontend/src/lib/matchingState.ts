import type { BatchSummary } from "../api/types";

export type MatchingState =
  "empty" | "reading" | "running" | "never" | "failed" | "stale" | "current";

/** Whether there are results to show, even if the latest run failed or is out of date. */
export function hasResults(summary: BatchSummary): boolean {
  const { matches, matching } = summary;
  const anyMatch = matches.auto_matched + matches.approved + matches.suggested + matches.rejected;
  return anyMatch > 0 || matching.last_run?.status === "SUCCEEDED";
}

/** Where matching stands, in the order a person has to deal with it. */
export function matchingState(summary: BatchSummary): MatchingState {
  const { documents, matching } = summary;
  if (matching.job) return "running";
  if (documents.total === 0) return "empty";
  if (documents.in_progress > 0) return "reading";
  if (!matching.last_run) return "never";
  if (matching.last_run?.status === "FAILED") return "failed";
  if (matching.is_stale) return "stale";
  return "current";
}

/** The model was asked during the last run and could not answer. */
export const aiWasUnavailable = (summary: BatchSummary): boolean =>
  summary.matching.last_run?.stats?.ai_available === false;
