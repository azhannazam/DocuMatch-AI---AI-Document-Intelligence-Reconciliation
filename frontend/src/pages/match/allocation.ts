import type { Allocation, BatchTransaction, InvoiceRow, MatchType } from "../../api/types";
import { formatAmount } from "../../lib/format";
import { fromMinor, toMinor } from "../../lib/money";

/* The arithmetic of a match by hand. Money stays in minor units. */

/** What is still open on an invoice: what it owes. */
export const invoiceLeft = (invoice: InvoiceRow): number =>
  Math.max(0, invoice.outstanding_minor ?? invoice.total_minor ?? 0);

/** What is still open on a payment: what is not allocated yet. */
export const paymentLeft = (payment: BatchTransaction): number =>
  Math.max(0, payment.amount_minor - payment.allocated_minor);

export type Shape = MatchType | "incomplete" | "invalid";

export function shapeOf(invoices: number, payments: number): Shape {
  if (invoices === 0 || payments === 0) return "incomplete";
  if (invoices > 1 && payments > 1) return "invalid";
  if (invoices > 1) return "ONE_TO_MANY";
  return payments > 1 ? "MANY_TO_ONE" : "ONE_TO_ONE";
}

export type AllocationRow = {
  key: string;
  invoiceId: number;
  paymentId: number;
  /** "INV-1" or the payment's description. */
  label: string;
  /** What the person typed, or the amount worked out for them. */
  text: string;
  typed: boolean;
  minor: number | null;
  /** The most this row can take. */
  max: number;
  error: string | null;
};

export type Plan = {
  shape: Shape;
  rows: AllocationRow[];
  total: number;
  /** About the whole: too much allocated, or what stays open. */
  problem: string | null;
  note: string | null;
};

const money = (minor: number) => formatAmount(fromMinor(minor));

/**
 * Pairs one side with each item of the other. Amounts that were not typed are filled in greedily,
 * as much as possible in order, which is also what the server does without allocations.
 */
export function planAllocations(
  invoices: InvoiceRow[],
  payments: BatchTransaction[],
  typed: Record<string, string>,
): Plan {
  const shape = shapeOf(invoices.length, payments.length);
  if (shape === "incomplete" || shape === "invalid") {
    return { shape, rows: [], total: 0, problem: null, note: null };
  }
  const manyInvoices = shape === "ONE_TO_MANY";
  const single = manyInvoices ? paymentLeft(payments[0]!) : invoiceLeft(invoices[0]!);
  const singleName = manyInvoices ? "the payment" : "the invoice";
  const many = manyInvoices
    ? invoices.map((invoice) => ({
        key: `INV:${invoice.id}`,
        invoiceId: invoice.id,
        paymentId: payments[0]!.id,
        label: invoice.invoice_number ?? "Invoice without number",
        max: invoiceLeft(invoice),
        limit: (max: string) => `This invoice owes only ${max}.`,
      }))
    : payments.map((payment) => ({
        key: `BT:${payment.id}`,
        invoiceId: invoices[0]!.id,
        paymentId: payment.id,
        label: payment.description,
        max: paymentLeft(payment),
        limit: (max: string) => `Only ${max} is left of this payment.`,
      }));

  let open = single;
  const rows = many.map(({ limit, ...item }): AllocationRow => {
    // One to one: the row is limited by both sides.
    const max = shape === "ONE_TO_ONE" ? Math.min(item.max, single) : item.max;
    const text = typed[item.key];
    if (text === undefined) {
      const minor = Math.max(0, Math.min(max, open));
      open -= minor;
      return { ...item, max, text: fromMinor(minor), typed: false, minor, error: null };
    }
    const minor = toMinor(text);
    let error: string | null = null;
    if (minor === null) error = "Enter an amount like 12.50.";
    else if (minor === 0) error = "Enter more than 0, or remove this item.";
    else if (minor > item.max) error = limit(money(item.max));
    else if (shape === "ONE_TO_ONE" && minor > single) {
      error = `Only ${money(single)} is left on the ${manyInvoices ? "payment" : "invoice"}.`;
    }
    open -= minor ?? 0;
    return { ...item, max, text, typed: true, minor, error };
  });

  const total = rows.reduce((sum, row) => sum + (row.minor ?? 0), 0);
  let problem: string | null = null;
  if (total > single && shape !== "ONE_TO_ONE") {
    problem = `Together this is ${money(total)}, but only ${money(single)} is left on ${singleName}. Lower the amounts.`;
  } else if (rows.some((row) => row.minor === 0 && !row.typed)) {
    problem = `Nothing is left on ${singleName} for the last ${manyInvoices ? "invoice" : "payment"}. Remove it, or lower the amounts above.`;
  }
  const owed = invoices.reduce((sum, invoice) => sum + invoiceLeft(invoice), 0);
  const paid = payments.reduce((sum, payment) => sum + paymentLeft(payment), 0);
  let note: string | null = null;
  if (!problem && total < owed) {
    note = `${money(owed - total)} of the ${invoices.length > 1 ? "invoices" : "invoice"} stays unpaid, so it will show as partly paid.`;
  } else if (!problem && total < paid) {
    note = `${money(paid - total)} of the ${payments.length > 1 ? "payments" : "payment"} stays unmatched.`;
  }
  return { shape, rows, total, problem, note };
}

export const isComplete = (plan: Plan) =>
  plan.rows.length > 0 && !plan.problem && plan.rows.every((row) => !row.error && row.minor);

export const toAllocations = (plan: Plan): Allocation[] =>
  plan.rows.map((row) => ({
    invoice_id: row.invoiceId,
    bank_transaction_id: row.paymentId,
    amount_minor: row.minor ?? 0,
  }));
