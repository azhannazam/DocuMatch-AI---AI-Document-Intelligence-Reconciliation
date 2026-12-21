import { describe, expect, it } from "vitest";
import { ApiError } from "../../api/client";
import { makeDetail, makeField, makeTransaction } from "../../test/server";
import {
  attention,
  checkDraft,
  checkValue,
  conflicts,
  isDirty,
  placeServerErrors,
  placeTransactionErrors,
  rebaseTransaction,
  toCorrections,
  toDraftLines,
  toTransactionForm,
  transactionChange,
  verifyBlocker,
  type Draft,
} from "./draft";

const draft = (part: Partial<Draft> = {}): Draft => ({
  base: makeDetail(),
  fields: {},
  lines: null,
  ...part,
});
const field = (name: string) => makeDetail().fields.find((item) => item.name === name)!;

describe("corrections", () => {
  it("sends only what differs, with the version it is based on", () => {
    const change = draft({
      fields: {
        total: " 1090.00 ",
        supplier_name: "Northwind Ltd ",
        due_date: "",
        invoice_number: "",
      },
    });
    expect(toCorrections(change)).toEqual({
      version: 3,
      fields: [
        { name: "invoice_number", value: null },
        { name: "total", value: "1090.00" },
      ],
    });
  });

  it("is not dirty when a value was changed back", () => {
    expect(isDirty(draft({ fields: { total: "1080.00" } }))).toBe(false);
    expect(isDirty(draft({ lines: toDraftLines(makeDetail().line_items) }))).toBe(false);
  });

  it("sends all line items once one differs, without empty rows", () => {
    const [line] = toDraftLines(makeDetail().line_items);
    const empty = { key: "new", description: " ", quantity: "", unit_price: "", amount: "" };
    expect(isDirty(draft({ lines: [line!, empty] }))).toBe(false);
    expect(toCorrections(draft({ lines: [{ ...line!, quantity: "2.5" }, empty] }))).toEqual({
      version: 3,
      line_items: [
        { description: "Paper", quantity: 2.5, unit_price: "500.00", amount: "1000.00" },
      ],
    });
  });

  it("puts the server's problem with a line on the row it means", () => {
    const [line] = toDraftLines(makeDetail().line_items);
    const empty = { key: "new", description: "", quantity: "", unit_price: "", amount: "" };
    const errors = placeServerErrors(draft({ lines: [empty, line!] }), [
      { field: "line_items.0.amount", issue: "must be an amount" },
      { field: "total", issue: "is wrong" },
      { field: "somewhere.else", issue: "?" },
    ]);
    expect(errors).toEqual({ "line-1.amount": "Must be an amount.", total: "Is wrong." });
  });
});

it.each([
  ["money", "1080.00", true],
  ["money", "1080", true],
  ["money", "1,080.00", false],
  ["money", "-5", false],
  ["money", "1.005", false],
  ["date", "2026-02-28", true],
  ["date", "2026-02-30", false],
  ["currency", "eur", true],
  ["currency", "EURO", false],
  ["money", "", true],
] as const)("checks a %s: %s", (kind, text, valid) => {
  expect(checkValue(kind, text) === null).toBe(valid);
});

it("checks changed fields and allows a discount line", () => {
  const [line] = toDraftLines(makeDetail().line_items);
  expect(
    checkDraft(draft({ fields: { total: "ten" }, lines: [{ ...line!, amount: "-10.00" }] })),
  ).toEqual({
    total: expect.any(String) as string,
  });
});

it("lists only values that both people changed", () => {
  const latest = makeDetail({
    version: 4,
    fields: makeDetail().fields.map((item) =>
      item.name === "total" || item.name === "invoice_number"
        ? { ...item, final_value: "7" }
        : item,
    ),
  });
  const mine = draft({ fields: { total: "8", supplier_name: "Me" } });
  expect(conflicts(mine, latest)).toEqual([{ name: "total", typed: "8", saved: "7" }]);
});

describe("attention", () => {
  it.each([
    ["an empty critical field", makeField("total", null), true],
    ["an empty optional field", makeField("tax", null), false],
    [
      "a critical value that is not in the document",
      makeField("total", "1", { is_grounded: false }),
      true,
    ],
    [
      "an optional value that is not in the document",
      makeField("tax", "1", { is_grounded: false }),
      false,
    ],
    ["any field with an issue", makeField("tax", "1", { issue: "Odd." }), true],
    [
      "a corrected value",
      makeField("total", "1", { is_grounded: false, was_corrected: true }),
      false,
    ],
  ])("%s", (_name, item, needed) => {
    expect(attention(item, null, false) !== null).toBe(needed);
  });

  it("ends when the value is entered or the document is verified", () => {
    const ungrounded = makeField("total", "1", { is_grounded: false });
    expect(attention(ungrounded, draft({ fields: { total: "2" } }), false)).toBeNull();
    expect(attention(ungrounded, null, true)).toBeNull();
    expect(attention(field("total"), draft({ fields: { total: " " } }), false)).not.toBeNull();
  });
});

it("blocks verifying for unsaved changes and names empty critical fields", () => {
  const missing = makeDetail({
    fields: [makeField("invoice_number", null), makeField("total", null)],
  });
  expect(verifyBlocker(missing, null)).toContain("Invoice number and Total");
  expect(verifyBlocker(makeDetail(), draft({ fields: { total: "1" } }))).toContain("Save");
  expect(verifyBlocker(makeDetail(), null)).toBeNull();
});

describe("transactions", () => {
  const row = makeTransaction();
  it("sends only changed values", () => {
    const form = { ...toTransactionForm(row), amount: "90.50", reference: "" };
    expect(transactionChange(row, form)).toEqual({ id: 1, amount: "90.50", reference: null });
    expect(transactionChange(row, toTransactionForm(row))).toBeNull();
  });

  it("clears the value date and the balance with null", () => {
    const full = makeTransaction({ value_date: "2026-01-21", balance: "-5.00" });
    const form = { ...toTransactionForm(full), value_date: "", balance: " " };
    expect(transactionChange(full, form)).toEqual({ id: 1, value_date: null, balance: null });
  });

  it("explains a row that is gone in words", () => {
    const error = new ApiError({
      status: 400,
      code: "VALIDATION_ERROR",
      message: "Some fields are not valid.",
      details: [{ field: "new_transactions.0.before_id", issue: "is not a transaction" }],
    });
    expect(placeTransactionErrors(error)).toEqual({
      errors: {},
      problem: expect.stringContaining("no longer there") as string,
    });
  });

  it("keeps typed values and takes the rest from the newer row", () => {
    const typed = { ...toTransactionForm(row), amount: "90.50" };
    const latest = makeTransaction({ amount: "95.00", description: "Changed by Bo" });
    expect(rebaseTransaction(typed, row, latest)).toMatchObject({
      amount: "90.50",
      description: "Changed by Bo",
    });
  });
});
