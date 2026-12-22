import { ApiError, errorMessage } from "../../api/client";
import type {
  Corrections,
  DocumentDetail,
  Field,
  LineItem,
  LineItemInput,
  NewTransaction,
  Transaction,
  TransactionChange,
} from "../../api/types";
import { sentence } from "../../lib/format";
import { fieldLabel, type FieldKind } from "../../lib/labels";

export type DraftLine = {
  key: string;
  description: string;
  quantity: string;
  unit_price: string;
  amount: string;
};
export type LineColumn = Exclude<keyof DraftLine, "key">;

/** What the user typed and has not saved. */
export type Draft = {
  /** The document as it was when the first change was made. Its version goes with the save. */
  base: DocumentDetail;
  /** Text by field name. */
  fields: Record<string, string>;
  /** All rows once one was touched, because the server replaces them as a whole. */
  lines: DraftLine[] | null;
};

const clean = (text: string): string | null => text.trim() || null;

export function draftValue(field: Field, draft: Draft | null): string {
  return draft?.fields[field.name] ?? field.final_value ?? "";
}

export const isFieldDirty = (field: Field, draft: Draft | null): boolean =>
  clean(draftValue(field, draft)) !== clean(field.final_value ?? "");

/** The app kept another value than the model's, such as the one printed on the page. */
export const isReplaced = (field: Field): boolean =>
  !field.was_corrected && field.ai_value !== field.final_value;

/** Nothing was read from the file: all data comes, or will come, from a person. */
export function isByHand({ doc_type, fields, import_report, status }: DocumentDetail): boolean {
  if (fields.length > 0) return fields.every((field) => field.ai_value === null);
  const isStatement = doc_type === "BANK_STATEMENT" || doc_type === "TRANSACTION_LISTING";
  // Reading a statement always leaves a report, even about no rows.
  return (
    isStatement && import_report === null && (status === "NEEDS_REVIEW" || status === "VERIFIED")
  );
}

/* ---------- Line items ---------- */

export function toDraftLines(items: LineItem[]): DraftLine[] {
  return items.map((item) => ({
    key: `line-${item.line_no}`,
    description: item.description ?? "",
    quantity: item.quantity === null ? "" : String(item.quantity),
    unit_price: item.unit_price ?? "",
    amount: item.amount ?? "",
  }));
}

const isBlank = (line: DraftLine) =>
  ![line.description, line.quantity, line.unit_price, line.amount].some(clean);

/** Rows that were added but left empty are not saved. */
export const filledLines = (lines: DraftLine[]) => lines.filter((line) => !isBlank(line));

export function toLineItems(lines: DraftLine[]): LineItemInput[] {
  return filledLines(lines).map((line) => {
    const quantity = clean(line.quantity);
    return {
      description: clean(line.description),
      quantity: quantity === null ? null : Number(quantity),
      unit_price: clean(line.unit_price),
      amount: clean(line.amount),
    };
  });
}

export function areLinesDirty(draft: Draft | null): boolean {
  if (!draft?.lines) return false;
  const saved = toLineItems(toDraftLines(draft.base.line_items));
  return JSON.stringify(toLineItems(draft.lines)) !== JSON.stringify(saved);
}

/* ---------- Whole document ---------- */

export function isDirty(draft: Draft | null): boolean {
  return (
    draft !== null &&
    (draft.base.fields.some((field) => isFieldDirty(field, draft)) || areLinesDirty(draft))
  );
}

/** The request body: only what differs from the base, with the version it was based on. */
export function toCorrections(draft: Draft): Corrections {
  const fields = draft.base.fields
    .filter((field) => isFieldDirty(field, draft))
    .map((field) => {
      const value = clean(draftValue(field, draft));
      const isCurrency = fieldLabel(field.name).kind === "currency";
      return { name: field.name, value: isCurrency ? (value?.toUpperCase() ?? null) : value };
    });
  return {
    version: draft.base.version,
    ...(fields.length > 0 && { fields }),
    ...(areLinesDirty(draft) && { line_items: toLineItems(draft.lines ?? []) }),
  };
}

/** Puts the typed values on top of a newer version of the document. */
export const rebase = (draft: Draft, latest: DocumentDetail): Draft => ({ ...draft, base: latest });

/** Values that both this user and someone else changed since the draft was started. */
export function conflicts(
  draft: Draft,
  latest: DocumentDetail,
): { name: string; typed: string; saved: string }[] {
  return latest.fields.flatMap((field) => {
    const before = draft.base.fields.find(({ name }) => name === field.name);
    if (!before || !isFieldDirty(before, draft) || !isFieldDirty(field, draft)) return [];
    if (before.final_value === field.final_value) return [];
    return [
      { name: field.name, typed: draftValue(before, draft).trim(), saved: field.final_value ?? "" },
    ];
  });
}

/* ---------- Checks ---------- */

function isCalendarDate(text: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(text)) return false;
  const date = new Date(`${text}T00:00:00Z`);
  return !Number.isNaN(date.getTime()) && date.toISOString().startsWith(text);
}

/** The contract's rules for corrected values. Empty is allowed: it clears the value. */
export function checkValue(kind: FieldKind, text: string): string | null {
  const value = text.trim();
  if (!value) return null;
  if (kind === "money" && !/^\d+(\.\d{1,2})?$/.test(value)) {
    return "Enter an amount like 1080.00, without a currency or thousands separators.";
  }
  if (kind === "date" && !isCalendarDate(value)) return "Enter a full date.";
  if (kind === "currency" && !/^[A-Za-z]{3}$/.test(value)) {
    return "Enter a three-letter code, such as EUR.";
  }
  return null;
}

/** For amounts that can be negative, such as a discount or an overdrawn balance. */
const checkSigned = (text: string) => checkValue("money", text.trim().replace(/^-(?=\d)/, ""));

const lineKinds: Record<LineColumn, (text: string) => string | null> = {
  description: () => null,
  quantity: (text) =>
    /^(\d+(\.\d+)?)?$/.test(text.trim()) ? null : "Enter a quantity like 2 or 2.5.",
  unit_price: checkSigned,
  amount: checkSigned,
};

export const lineErrorKey = (line: DraftLine, column: LineColumn) => `${line.key}.${column}`;

/** Problems in the changed values, by field name or by row and column. */
export function checkDraft(draft: Draft): Record<string, string> {
  const errors: Record<string, string> = {};
  for (const field of draft.base.fields) {
    if (!isFieldDirty(field, draft)) continue;
    const problem = checkValue(fieldLabel(field.name).kind, draftValue(field, draft));
    if (problem) errors[field.name] = problem;
  }
  for (const line of draft.lines ?? []) {
    for (const column of Object.keys(lineKinds) as LineColumn[]) {
      const problem = lineKinds[column](line[column]);
      if (problem) errors[lineErrorKey(line, column)] = problem;
    }
  }
  return errors;
}

/** The server's problems by our keys. It names a line by its place among those that were sent. */
export function placeServerErrors(
  draft: Draft,
  details: { field: string; issue: string }[],
): Record<string, string> {
  const errors: Record<string, string> = {};
  for (const { field, issue } of details) {
    const [, index, column] = /^line_items\.(\d+)\.(\w+)$/.exec(field) ?? [];
    const line = index === undefined ? undefined : filledLines(draft.lines ?? [])[Number(index)];
    const key = line ? `${line.key}.${column}` : field;
    if (line || draft.base.fields.some(({ name }) => name === field)) errors[key] = sentence(issue);
  }
  return errors;
}

/* ---------- What needs a person ---------- */

/** Why a field needs attention, in words, or null. */
export function attention(
  field: Field,
  draft: Draft | null,
  verified: boolean,
  byHand = false,
): string | null {
  const empty = !draftValue(field, draft).trim();
  if (field.is_critical && empty) {
    return (
      field.issue ??
      (byHand ? "This value is required." : "Not found in the document. Enter it here.")
    );
  }
  // A person has dealt with these.
  if (verified || field.was_corrected || isFieldDirty(field, draft)) return null;
  if (field.issue) return field.issue;
  if (field.is_critical && field.is_grounded === false) {
    return "This value does not appear in the document’s text. Compare it with the page.";
  }
  if (isUncertain(field)) {
    return "The reading of this value is uncertain. Compare it with the page.";
  }
  return null;
}

/** Below 0.6 for any field, below 0.8 for the ones matching depends on. */
export const isUncertain = ({ confidence, is_critical }: Field): boolean =>
  confidence !== null && (confidence < 0.6 || (is_critical && confidence < 0.8));

/** Why the document cannot be marked as verified yet, or null when it can. */
export function verifyBlocker(document: DocumentDetail, draft: Draft | null): string | null {
  if (isDirty(draft)) return "Save your corrections before marking this as verified.";
  const missing = document.fields
    .filter((field) => field.is_critical && !field.final_value?.trim())
    .map((field) => fieldLabel(field.name).text);
  if (missing.length === 0) return null;
  return `Enter and save ${new Intl.ListFormat("en-GB").format(missing)} before marking this as verified.`;
}

/* ---------- Transactions ---------- */

export type TransactionForm = {
  txn_date: string;
  value_date: string;
  description: string;
  reference: string;
  /** Empty until it is chosen for a new transaction. */
  direction: Transaction["direction"] | "";
  amount: string;
  balance: string;
};
export type TransactionErrors = Partial<Record<keyof TransactionForm, string>>;

export const emptyTransactionForm: TransactionForm = {
  txn_date: "",
  value_date: "",
  description: "",
  reference: "",
  direction: "",
  amount: "",
  balance: "",
};

export const toTransactionForm = (row: Transaction): TransactionForm => ({
  txn_date: row.txn_date,
  value_date: row.value_date ?? "",
  description: row.description,
  reference: row.reference ?? "",
  direction: row.direction,
  amount: row.amount,
  balance: row.balance ?? "",
});

export function checkTransaction(form: TransactionForm): TransactionErrors {
  const found: Record<keyof TransactionForm, string | null> = {
    txn_date: form.txn_date ? checkValue("date", form.txn_date) : "Enter the date.",
    value_date: checkValue("date", form.value_date),
    description: form.description.trim() ? null : "Enter a description.",
    reference: null,
    direction: form.direction ? null : "Choose debit or credit.",
    amount: form.amount.trim() ? checkValue("money", form.amount) : "Enter the amount.",
    balance: checkSigned(form.balance),
  };
  return Object.fromEntries(Object.entries(found).filter(([, text]) => text));
}

/** Only what differs from the stored row, or null when nothing does. */
export function transactionChange(
  row: Transaction,
  form: TransactionForm,
): TransactionChange | null {
  const change: TransactionChange = { id: row.id };
  if (form.txn_date !== row.txn_date) change.txn_date = form.txn_date;
  if (clean(form.value_date) !== row.value_date) change.value_date = clean(form.value_date);
  if (form.description.trim() !== row.description) change.description = form.description.trim();
  if (clean(form.reference) !== row.reference) change.reference = clean(form.reference);
  if (form.direction && form.direction !== row.direction) change.direction = form.direction;
  if (form.amount.trim() !== row.amount) change.amount = form.amount.trim();
  if (clean(form.balance) !== row.balance) change.balance = clean(form.balance);
  return Object.keys(change).length > 1 ? change : null;
}

/** The request for a form without errors. Null while the direction is not chosen. */
export function toNewTransaction(form: TransactionForm, beforeId?: number): NewTransaction | null {
  if (!form.direction) return null;
  const reference = clean(form.reference);
  const valueDate = clean(form.value_date);
  const balance = clean(form.balance);
  return {
    txn_date: form.txn_date,
    description: form.description.trim(),
    direction: form.direction,
    amount: form.amount.trim(),
    ...(reference && { reference }),
    ...(valueDate && { value_date: valueDate }),
    ...(balance && { balance }),
    ...(beforeId !== undefined && { before_id: beforeId }),
  };
}

/** Moves a form to a newer stored row: what the user typed stays, everything else is updated. */
export function rebaseTransaction(
  form: TransactionForm,
  before: Transaction,
  latest: Transaction,
): TransactionForm {
  const old = toTransactionForm(before);
  const typed = Object.entries(form).filter(([key, text]) => text !== old[key as keyof typeof old]);
  return { ...toTransactionForm(latest), ...Object.fromEntries(typed) };
}

const MISSING_ROW = /^(deleted_)?transactions\.\d+$|\.before_id$/;

/** Whether the server refused a change because the row is not there any more. */
export const isRowGone = (error: unknown): boolean =>
  error instanceof ApiError && error.details.some(({ field }) => MISSING_ROW.test(field));

/** Splits a refusal into the problems of single inputs and a message about the rest. */
export function placeTransactionErrors(error: unknown): {
  errors: TransactionErrors;
  problem: string;
} {
  const errors: TransactionErrors = {};
  if (isRowGone(error)) {
    return {
      errors,
      problem: "The row you chose is no longer there. Someone else may have deleted it.",
    };
  }
  const messages = new Set([errorMessage(error)]);
  for (const { field, issue } of error instanceof ApiError ? error.details : []) {
    const name = field.split(".").at(-1) ?? "";
    if (name in emptyTransactionForm) errors[name as keyof TransactionForm] = sentence(issue);
    else messages.add(sentence(issue));
  }
  return { errors, problem: [...messages].join(" ") };
}
