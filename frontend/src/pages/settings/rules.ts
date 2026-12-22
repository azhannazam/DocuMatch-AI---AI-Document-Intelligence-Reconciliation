import type { Settings } from "../../api/types";
import { fromMinor, toMinor } from "../../lib/money";

/* The matching rules of spec 6.4 as a form. Amounts are typed in currency units, stored in cents. */

type Kind = "percent" | "points" | "money" | "days" | "bool";
export type RuleField = {
  key: Exclude<keyof Settings, "suspicious_rules">;
  label: string;
  help: string;
  kind: Kind;
  max?: number;
};

export const ruleGroups: { title: string; fields: RuleField[] }[] = [
  {
    title: "Matching without a person",
    fields: [
      {
        key: "auto_match_min_score",
        label: "Score needed",
        help: "Out of 100. A match below this needs a person. Default 85.",
        kind: "points",
      },
      {
        key: "auto_match_min_margin",
        label: "Lead over the next candidate",
        help: "Points the best payment must be ahead of the second best. Default 10.",
        kind: "points",
      },
      {
        key: "require_approval_for_auto_matches",
        label: "A person approves every automatic match as well",
        help: "Until then, the invoice does not count as reconciled.",
        kind: "bool",
      },
    ],
  },
  {
    title: "What counts as a fit",
    fields: [
      {
        key: "amount_tolerance_minor",
        label: "Allowed difference in amount",
        help: "In the batch’s currency, such as 0.50. 0 means amounts must agree to the cent.",
        kind: "money",
      },
      {
        key: "payment_window_days_before",
        label: "Days a payment may come before the invoice date",
        help: "Default 0.",
        kind: "days",
        max: 365,
      },
      {
        key: "payment_window_days_after",
        label: "Days a payment may come after the invoice date",
        help: "Default 90.",
        kind: "days",
        max: 3650,
      },
      {
        key: "supplier_similarity_min",
        label: "How alike supplier names must be",
        help: "100 means written the same. Default 85.",
        kind: "points",
      },
    ],
  },
  {
    title: "Reading and checks",
    fields: [
      {
        key: "review_confidence_threshold",
        label: "Confidence needed to skip review",
        help: "In percent. A document whose important values are read less surely goes to review. Default 80.",
        kind: "percent",
      },
      {
        key: "expect_receipts",
        label: "Every payment should have a receipt",
        help: "Payments without one are reported.",
        kind: "bool",
      },
      {
        key: "round_amount_threshold_minor",
        label: "Report round amounts from",
        help: "Payments of whole thousands from this amount, without an invoice. Default 1000.00.",
        kind: "money",
      },
      {
        key: "duplicate_payment_window_days",
        label: "Days in which a repeated payment counts as double",
        help: "Default 7.",
        kind: "days",
        max: 365,
      },
    ],
  },
];

export const allFields = ruleGroups.flatMap((group) => group.fields);
export type RuleForm = Record<RuleField["key"], string | boolean> & { suspicious_rules: string[] };

export function toForm(settings: Settings): RuleForm {
  const form = { suspicious_rules: [...settings.suspicious_rules] } as RuleForm;
  for (const { key, kind } of allFields) {
    const value = settings[key];
    form[key] =
      kind === "bool"
        ? Boolean(value)
        : kind === "money"
          ? fromMinor(Number(value))
          : kind === "percent"
            ? String(Math.round(Number(value) * 100))
            : String(value);
  }
  return form;
}

function check(field: RuleField, text: string): string | null {
  const value = text.trim();
  if (field.kind === "money") {
    return toMinor(value) === null ? "Enter an amount like 0.50, without a currency." : null;
  }
  if (!/^\d+$/.test(value)) return "Enter a whole number.";
  const max = field.kind === "days" ? (field.max ?? 365) : 100;
  return Number(value) > max ? `Enter at most ${max}.` : null;
}

/** The changed settings for the server, or the problems by field. */
export function fromForm(
  form: RuleForm,
  saved: Settings,
): { changes: Partial<Settings>; errors: Partial<Record<keyof Settings, string>> } {
  const changes: Partial<Record<keyof Settings, unknown>> = {};
  const errors: Partial<Record<keyof Settings, string>> = {};
  for (const field of allFields) {
    const value = form[field.key];
    if (typeof value === "boolean") {
      if (value !== saved[field.key]) changes[field.key] = value;
      continue;
    }
    const problem = check(field, value);
    if (problem) {
      errors[field.key] = problem;
      continue;
    }
    const number =
      field.kind === "money"
        ? (toMinor(value) ?? 0)
        : field.kind === "percent"
          ? Number(value) / 100
          : Number(value);
    if (number !== saved[field.key]) changes[field.key] = number;
  }
  const rules = [...form.suspicious_rules].sort();
  if (rules.join() !== [...saved.suspicious_rules].sort().join()) changes.suspicious_rules = rules;
  return { changes: changes as Partial<Settings>, errors };
}
