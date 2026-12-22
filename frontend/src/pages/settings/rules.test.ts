import { expect, it } from "vitest";
import type { Settings } from "../../api/types";
import { fromForm, toForm } from "./rules";

const saved: Settings = {
  review_confidence_threshold: 0.8,
  amount_tolerance_minor: 0,
  payment_window_days_before: 0,
  payment_window_days_after: 90,
  auto_match_min_score: 85,
  auto_match_min_margin: 10,
  supplier_similarity_min: 85,
  require_approval_for_auto_matches: false,
  expect_receipts: false,
  round_amount_threshold_minor: 100000,
  duplicate_payment_window_days: 7,
  suspicious_rules: ["SUS-1", "SUS-2"],
};

it("shows amounts in currency units and confidence in percent", () => {
  const form = toForm(saved);
  expect(form.round_amount_threshold_minor).toBe("1000.00");
  expect(form.amount_tolerance_minor).toBe("0.00");
  expect(form.review_confidence_threshold).toBe("80");
});

it("sends only what changed, in the server's units", () => {
  const form = {
    ...toForm(saved),
    amount_tolerance_minor: "0.5",
    review_confidence_threshold: "75",
    expect_receipts: true,
    suspicious_rules: ["SUS-2", "SUS-1", "SUS-7"],
  };
  expect(fromForm(form, saved)).toEqual({
    changes: {
      amount_tolerance_minor: 50,
      review_confidence_threshold: 0.75,
      expect_receipts: true,
      suspicious_rules: ["SUS-1", "SUS-2", "SUS-7"],
    },
    errors: {},
  });
  expect(fromForm(toForm(saved), saved).changes).toEqual({});
});

it("names the problems in plain words", () => {
  const form = { ...toForm(saved), amount_tolerance_minor: "1,00", auto_match_min_score: "120" };
  expect(fromForm(form, saved).errors).toEqual({
    amount_tolerance_minor: "Enter an amount like 0.50, without a currency.",
    auto_match_min_score: "Enter at most 100.",
  });
});
