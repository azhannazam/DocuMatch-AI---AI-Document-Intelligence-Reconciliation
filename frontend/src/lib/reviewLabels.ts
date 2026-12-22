import type {
  ExceptionStatus,
  MatchStatus,
  ReconciliationStatus,
  ScoreBreakdown,
  Severity,
} from "../api/types";
import type { Tone } from "./labels";

type Label = { text: string; tone: Tone };

export const reconciliationStatus: Record<ReconciliationStatus, Label> = {
  UNMATCHED: { text: "Unmatched", tone: "neutral" },
  SUGGESTED: { text: "Suggested", tone: "info" },
  PARTIALLY_MATCHED: { text: "Partly paid", tone: "warn" },
  RECONCILED: { text: "Reconciled", tone: "ok" },
  EXCLUDED: { text: "Not matched", tone: "neutral" },
};

export const matchStatus: Record<MatchStatus, Label> = {
  SUGGESTED: { text: "Suggested", tone: "info" },
  AUTO_MATCHED: { text: "Matched automatically", tone: "ok" },
  APPROVED: { text: "Approved", tone: "ok" },
  REJECTED: { text: "Rejected", tone: "neutral" },
};

export const exceptionStatus: Record<ExceptionStatus, Label & { meaning: string }> = {
  OPEN: { text: "Open", tone: "warn", meaning: "Waiting for a decision" },
  APPROVED: { text: "Approved", tone: "ok", meaning: "Accepted as fine" },
  REJECTED: { text: "Rejected", tone: "bad", meaning: "Confirmed as a problem" },
  RESOLVED: { text: "Resolved", tone: "neutral", meaning: "No longer found by the checks" },
};

export const severity: Record<Severity, Label> = {
  HIGH: { text: "High", tone: "bad" },
  MEDIUM: { text: "Medium", tone: "warn" },
  LOW: { text: "Low", tone: "neutral" },
};
export const severities: Severity[] = ["HIGH", "MEDIUM", "LOW"];

type ExceptionText = {
  title: string;
  /** Approving means this. */
  fine: string;
  /** Rejecting means this. */
  problem: string;
};

export const exceptionTypes: Record<string, ExceptionText> = {
  DUPLICATE_INVOICE: {
    title: "Possible duplicate invoice",
    fine: "they are two different invoices, and both are due",
    problem: "it is the same invoice twice, and it must be paid only once",
  },
  DUPLICATE_PAYMENT: {
    title: "Possible double payment",
    fine: "both payments are correct, for example two separate orders",
    problem: "the same bill was paid twice, and the money has to be asked back",
  },
  AMOUNT_MISMATCH: {
    title: "Amounts do not agree",
    fine: "the difference is explained, for example a bank fee or a discount",
    problem: "too much or too little was paid, and someone has to follow it up",
  },
  ARITHMETIC_MISMATCH: {
    title: "Sums do not add up",
    fine: "the document is right, for example rounding or a misread line",
    problem: "the document itself is wrong and has to be corrected by its sender",
  },
  MISSING_PAYMENT: {
    title: "Invoice without payment",
    fine: "no payment is needed yet, for example it is due later or was paid another way",
    problem: "the invoice should have been paid and was not",
  },
  MISSING_INVOICE: {
    title: "Payment without invoice",
    fine: "the payment needs no invoice, for example a tax or a salary",
    problem: "money went out without a bill, and somebody has to find out why",
  },
  MISSING_RECEIPT: {
    title: "Payment without receipt",
    fine: "no receipt is needed for this payment",
    problem: "a receipt is missing and has to be obtained",
  },
  SUSPICIOUS_TRANSACTION: {
    title: "Unusual payment",
    fine: "you checked the payment and it is in order",
    problem: "the payment is wrong or suspicious and has to be followed up",
  },
  LOW_CONFIDENCE_EXTRACTION: {
    title: "Uncertain reading",
    fine: "you compared the values with the page and they are right",
    problem: "the document cannot be relied on, for example it is unreadable",
  },
  EXTRACTION_FAILED: {
    title: "Document could not be read",
    fine: "the document is not needed for this batch",
    problem: "the document is needed and is still missing its data",
  },
  DATE_ANOMALY: {
    title: "Unusual date",
    fine: "the date is right, even though it looks odd",
    problem: "the date is wrong on the document",
  },
  CURRENCY_MISMATCH: {
    title: "Other currency",
    fine: "the other currency is expected and was dealt with",
    problem: "the currency is wrong, or the amount cannot be compared",
  },
};

export function exceptionText(type: string): ExceptionText {
  return (
    exceptionTypes[type] ?? {
      title: type.charAt(0) + type.slice(1).toLowerCase().replaceAll("_", " "),
      fine: "you checked it and it is in order",
      problem: "it really is a problem that someone has to fix",
    }
  );
}

/** Rule checks of a match, in words a reviewer understands. */
const ruleNames: Record<string, string> = {
  CURRENCY_EQUAL: "Same currency",
  AMOUNT_EQUAL: "Amounts agree",
  DATE_WINDOW: "Paid within the allowed days",
  IDENTIFIER_OR_SUPPLIER: "Invoice number or supplier named in the payment",
  SCORE: "Score high enough",
  UNAMBIGUOUS: "No other candidate fits as well",
  DOCUMENTS_CHECKED: "Documents read without doubt",
  ONE_TO_ONE: "One payment for one invoice",
  ON_BANK_STATEMENT: "Found on the bank statement",
};

export const ruleName = (rule: string): string =>
  ruleNames[rule] ?? rule.charAt(0) + rule.slice(1).toLowerCase().replaceAll("_", " ");

/** What a failed rule check means, in a few lower-case words: "amounts do not agree". */
const ruleMisses: Record<string, string> = {
  CURRENCY_EQUAL: "currencies differ",
  AMOUNT_EQUAL: "amounts do not agree",
  DATE_WINDOW: "paid outside the allowed days",
  IDENTIFIER_OR_SUPPLIER: "neither invoice number nor supplier named in the payment",
  SCORE: "score too low",
  UNAMBIGUOUS: "another candidate fits as well",
  DOCUMENTS_CHECKED: "documents not read without doubt",
  ONE_TO_ONE: "not one payment for one invoice",
  ON_BANK_STATEMENT: "not found on the bank statement",
};

export const ruleMiss = (rule: string): string =>
  ruleMisses[rule] ?? `not met: ${ruleName(rule).toLowerCase()}`;

export const scoreParts: {
  key: Exclude<keyof ScoreBreakdown, "total">;
  text: string;
  max: number;
}[] = [
  { key: "amount", text: "Amount", max: 40 },
  { key: "identifier", text: "Invoice number", max: 35 },
  { key: "supplier", text: "Supplier name", max: 15 },
  { key: "date", text: "Date", max: 10 },
  { key: "receipt", text: "Receipt", max: 5 },
];

export const suspiciousRules: { code: string; text: string }[] = [
  { code: "SUS-1", text: "The same amount paid to the same party twice within a few days" },
  { code: "SUS-2", text: "A payment dated before its invoice" },
  { code: "SUS-3", text: "A large round amount without an invoice" },
  { code: "SUS-4", text: "A payment to someone who sent no invoice in this batch" },
  { code: "SUS-5", text: "An unusually high or low amount for a supplier" },
  { code: "SUS-6", text: "An invoice that was paid more than once" },
  { code: "SUS-7", text: "A payment larger than its invoice" },
];
