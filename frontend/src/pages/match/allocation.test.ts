import { expect, it } from "vitest";
import { makeInvoiceRow, makeTransactionRow } from "../../test/server";
import { isComplete, planAllocations, shapeOf, toAllocations } from "./allocation";

const invoice = (id: number, owed: number) =>
  makeInvoiceRow({ id, invoice_number: `INV-${id}`, outstanding_minor: owed, total_minor: owed });
const payment = (id: number, amount: number, allocated = 0) =>
  makeTransactionRow({ id, amount_minor: amount, allocated_minor: allocated });

it("knows the shapes the server accepts", () => {
  expect(shapeOf(1, 1)).toBe("ONE_TO_ONE");
  expect(shapeOf(3, 1)).toBe("ONE_TO_MANY");
  expect(shapeOf(1, 2)).toBe("MANY_TO_ONE");
  expect(shapeOf(2, 2)).toBe("invalid");
  expect(shapeOf(0, 1)).toBe("incomplete");
});

it("allocates as much as possible when nothing is typed", () => {
  const plan = planAllocations([invoice(1, 50000)], [payment(5, 30000), payment(6, 30000)], {});
  expect(plan.rows.map((row) => row.minor)).toEqual([30000, 20000]);
  expect(isComplete(plan)).toBe(true);
  expect(plan.note).toBe("100.00 of the payments stays unmatched.");
  expect(toAllocations(plan)).toEqual([
    { invoice_id: 1, bank_transaction_id: 5, amount_minor: 30000 },
    { invoice_id: 1, bank_transaction_id: 6, amount_minor: 20000 },
  ]);
});

it("uses what is left of a payment that is partly allocated", () => {
  const plan = planAllocations([invoice(1, 108000)], [payment(5, 108000, 100000)], {});
  expect(plan.rows[0]?.minor).toBe(8000);
  expect(plan.note).toBe("1,000.00 of the invoice stays unpaid, so it will show as partly paid.");
});

it("explains over-allocation in plain words", () => {
  const one = planAllocations([invoice(1, 10000)], [payment(5, 20000)], { "BT:5": "150" });
  expect(one.rows[0]?.error).toBe("Only 100.00 is left on the invoice.");
  expect(isComplete(one)).toBe(false);

  const many = planAllocations([invoice(1, 10000), invoice(2, 10000)], [payment(5, 15000)], {
    "INV:1": "100",
    "INV:2": "100",
  });
  expect(many.problem).toBe(
    "Together this is 200.00, but only 150.00 is left on the payment. Lower the amounts.",
  );
  const row = planAllocations([invoice(1, 10000), invoice(2, 10000)], [payment(5, 50000)], {
    "INV:2": "120",
  });
  expect(row.rows[1]?.error).toBe("This invoice owes only 100.00.");
});

it("refuses text that is not an amount, and zero", () => {
  const plan = planAllocations([invoice(1, 10000)], [payment(5, 10000)], { "BT:5": "1,00" });
  expect(plan.rows[0]?.error).toBe("Enter an amount like 12.50.");
  const zero = planAllocations([invoice(1, 10000)], [payment(5, 10000)], { "BT:5": "0" });
  expect(zero.rows[0]?.error).toMatch(/more than 0/);
});

it("fills the rest after a typed amount", () => {
  const plan = planAllocations([invoice(1, 10000), invoice(2, 10000)], [payment(5, 15000)], {
    "INV:1": "70",
  });
  expect(plan.rows.map((row) => row.minor)).toEqual([7000, 8000]);
});
