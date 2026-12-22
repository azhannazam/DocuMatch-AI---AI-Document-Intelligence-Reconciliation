import { expect, it } from "vitest";
import { rangeProblem, readFilters, readTab, toQuery } from "./filters";

const params = (text: string) => new URLSearchParams(text);

it("reads the tab and falls back to Matched", () => {
  expect(readTab(params("tab=approval"))).toBe("approval");
  expect(readTab(params("tab=nonsense"))).toBe("matched");
});

it("keeps only valid filters from the address", () => {
  const { filters, count, extra } = readFilters(
    params(
      "q=north&status=APPROVED&amount_min=12.5&amount_max=12,50&date_from=2026-01-01&date_to=2026-13-01&score_min=101&score_max=80",
    ),
    ["AUTO_MATCHED", "APPROVED"],
  );
  expect(filters).toEqual({
    q: "north",
    status: "APPROVED",
    amount_min: "12.5",
    amount_max: "",
    date_from: "2026-01-01",
    date_to: "",
    score_min: "",
    score_max: "80",
  });
  expect(count).toBe(5);
  expect(extra).toBe(4);
});

it("ignores a status that the tab does not show", () => {
  expect(readFilters(params("status=REJECTED"), ["SUGGESTED"]).filters.status).toBe("");
});

it("asks the server for all statuses of the tab unless one is chosen", () => {
  const { filters } = readFilters(params(""), []);
  expect(toQuery(filters, ["AUTO_MATCHED", "APPROVED"]).status).toEqual([
    "AUTO_MATCHED",
    "APPROVED",
  ]);
  expect(toQuery({ ...filters, status: "APPROVED" }, ["AUTO_MATCHED", "APPROVED"]).status).toEqual([
    "APPROVED",
  ]);
});

it("explains ranges that cannot match", () => {
  const { filters } = readFilters(params("amount_min=20&amount_max=3"), []);
  expect(rangeProblem(filters)).toMatch(/lowest amount/);
  expect(rangeProblem(readFilters(params("amount_min=2&amount_max=3"), []).filters)).toBeNull();
});
