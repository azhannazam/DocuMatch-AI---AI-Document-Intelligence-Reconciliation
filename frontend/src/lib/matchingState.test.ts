import { expect, it } from "vitest";
import { makeSummary, neverMatched } from "../test/server";
import { aiWasUnavailable, hasResults, matchingState } from "./matchingState";

const job = {
  id: 5,
  job_type: "MATCHING",
  status: "RUNNING" as const,
  progress: 0.2,
  attempts: 1,
  last_error: null,
  batch_id: 7,
};

it("says where matching stands, most urgent first", () => {
  const base = makeSummary();
  expect(matchingState(base)).toBe("current");
  expect(matchingState(neverMatched())).toBe("never");
  expect(matchingState(makeSummary({ matching: { ...base.matching, is_stale: true } }))).toBe(
    "stale",
  );
  expect(matchingState(makeSummary({ matching: { ...base.matching, job } }))).toBe("running");
  expect(matchingState(makeSummary({ documents: { ...base.documents, in_progress: 1 } }))).toBe(
    "reading",
  );
  expect(matchingState(makeSummary({ documents: { ...base.documents, total: 0 } }))).toBe("empty");
  const failed = { ...base.matching.last_run!, status: "FAILED" as const };
  expect(matchingState(makeSummary({ matching: { ...base.matching, last_run: failed } }))).toBe(
    "failed",
  );
});

it("knows whether there are results and whether the AI was missing", () => {
  expect(hasResults(makeSummary())).toBe(true);
  expect(hasResults(neverMatched())).toBe(false);
  expect(aiWasUnavailable(makeSummary())).toBe(false);
  const base = makeSummary();
  const run = base.matching.last_run!;
  expect(
    aiWasUnavailable(
      makeSummary({
        matching: {
          ...base.matching,
          last_run: { ...run, stats: { ...run.stats!, ai_available: false } },
        },
      }),
    ),
  ).toBe(true);
});
