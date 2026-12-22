import { expect, it } from "vitest";
import { describeEvidence } from "./evidence";

it("writes evidence for people and leaves ids out", () => {
  expect(
    describeEvidence({
      invoice_id: 11,
      invoice_number: "INV-1",
      total_minor: 108000,
      total: "1080.00",
      difference_minor: -250,
      invoice_date: "2026-01-08",
      window_days: 7,
      is_checked: false,
      references: ["A", "B"],
      empty: null,
    }),
  ).toEqual([
    { label: "Invoice number", value: "INV-1" },
    { label: "Total", value: "1,080.00" },
    { label: "Difference", value: "−2.50" },
    { label: "Invoice date", value: "8 Jan 2026" },
    { label: "Window days", value: "7" },
    { label: "Is checked", value: "No" },
    { label: "References", value: "A, B" },
  ]);
});
