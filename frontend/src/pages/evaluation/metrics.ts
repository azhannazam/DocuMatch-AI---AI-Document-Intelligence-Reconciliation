import type { EvalMetrics, EvalRun, EvalRunStatus, Metric } from "../../api/types";
import type { Tone } from "../../lib/labels";

/** A figure as a run measured it. `value` null means there was nothing to count. */
export type Figure = { value: number | null; numerator: number; denominator: number };

export type MetricDefinition = {
  key: string;
  title: string;
  /** What the numerator and denominator count, as "37 of 40 invoices". */
  counts: (figure: Figure) => string;
  /** Lower is better for this one. */
  lowerIsBetter?: boolean;
  read: (metrics: Partial<EvalMetrics>) => Figure | null;
};

const plain =
  (key: "invoice_number" | "total_amount" | "invoice_date" | "supplier_name" | "matching") =>
  (metrics: Partial<EvalMetrics>): Figure | null =>
    figure(metrics[key]);

function figure(metric: Metric | undefined): Figure | null {
  if (!metric) return null;
  return { value: metric.value, numerator: metric.numerator, denominator: metric.denominator };
}

const of = (noun: string) => (figure: Figure) =>
  `${figure.numerator} of ${figure.denominator} ${noun}`;

/** The figures that spec 2.9 asks for, titled as the end-to-end tests expect. */
export const headline: MetricDefinition[] = [
  {
    key: "invoice_number",
    title: "Invoice number accuracy",
    counts: of("invoices read correctly"),
    read: plain("invoice_number"),
  },
  {
    key: "total_amount",
    title: "Total amount accuracy",
    counts: of("totals read correctly"),
    read: plain("total_amount"),
  },
  {
    key: "duplicates_precision",
    title: "Duplicate precision",
    counts: of("flagged pairs were real duplicates"),
    read: ({ duplicates: d }) =>
      d ? { value: d.precision, numerator: d.tp, denominator: d.tp + d.fp } : null,
  },
  {
    key: "duplicates_recall",
    title: "Duplicate recall",
    counts: of("real duplicate pairs were found"),
    read: ({ duplicates: d }) =>
      d ? { value: d.recall, numerator: d.tp, denominator: d.tp + d.fn } : null,
  },
  {
    key: "matching",
    title: "Matching accuracy",
    counts: of("invoices matched to the right payments"),
    read: plain("matching"),
  },
  {
    key: "human_review",
    title: "Documents needing review",
    counts: of("documents"),
    lowerIsBetter: true,
    read: ({ human_review: h }) => figure(h),
  },
];

/** Further figures the runner measures. */
export const secondary: MetricDefinition[] = [
  {
    key: "invoice_date",
    title: "Invoice date accuracy",
    counts: of("dates read correctly"),
    read: plain("invoice_date"),
  },
  {
    key: "supplier_name",
    title: "Supplier name accuracy",
    counts: of("suppliers read correctly"),
    read: plain("supplier_name"),
  },
  {
    key: "review_usefulness",
    title: "Wrong values sent to review",
    counts: of("invoices with a wrong value"),
    read: ({ review_usefulness: r }) => figure(r),
  },
];

const percent = new Intl.NumberFormat("en-GB", { style: "percent", maximumFractionDigits: 1 });

export function formatPercent(value: number): string {
  return percent.format(value);
}

/** Groups of items that can be wrong, keyed as the API names them. */
export const metricGroups: Record<string, string> = {
  INVOICE_NUMBER: "Invoice number",
  TOTAL_AMOUNT: "Total amount",
  INVOICE_DATE: "Invoice date",
  SUPPLIER_NAME: "Supplier name",
  DUPLICATE_DETECTION: "Duplicates",
  TRANSACTION_MATCHING: "Matching",
};

export const outcomes: Record<string, string> = {
  CORRECT: "Correct",
  INCORRECT: "Wrong",
  TP: "Found",
  FP: "Flagged but not real",
  FN: "Missed",
  TN: "Correctly not flagged",
  FLAGGED: "Sent to review",
  NOT_FLAGGED: "Not sent to review",
};

export const runStatus: Record<EvalRunStatus, { text: string; tone: Tone }> = {
  RUNNING: { text: "Running", tone: "info" },
  SUCCEEDED: { text: "Finished", tone: "ok" },
  FAILED: { text: "Failed", tone: "bad" },
};

export const runSources: Record<EvalRun["source"], string> = {
  APP: "Started in the app",
  CLI: "Command line (run_eval.py)",
};

/**
 * Where two values differ: the part of `value` between what both share at the start and at the end.
 * Null when they share nothing, as marking the whole value would tell nothing.
 */
export function differingPart(value: string, other: string): [number, number] | null {
  const shortest = Math.min(value.length, other.length);
  let start = 0;
  while (start < shortest && value[start] === other[start]) start += 1;
  let end = 0;
  while (
    end < shortest - start &&
    value[value.length - 1 - end] === other[other.length - 1 - end]
  ) {
    end += 1;
  }
  if (start === 0 && end === 0) return null;
  return [start, value.length - end];
}
