import type { BatchStatus, Direction, DocStatus, DocType, Role, UploadDocType } from "../api/types";

export type Tone = "neutral" | "info" | "ok" | "warn" | "bad";
type Label = { text: string; tone: Tone };

export const batchStatus: Record<BatchStatus, Label> = {
  OPEN: { text: "Open", tone: "info" },
  PROCESSING: { text: "Processing", tone: "info" },
  READY_FOR_REVIEW: { text: "Ready for review", tone: "warn" },
  CLOSED: { text: "Closed", tone: "neutral" },
};

export const docStatus: Record<DocStatus, Label> = {
  UPLOADED: { text: "Uploaded", tone: "neutral" },
  QUEUED: { text: "Queued", tone: "neutral" },
  OCR_RUNNING: { text: "Reading", tone: "info" },
  EXTRACTING: { text: "Extracting", tone: "info" },
  MAPPING_REQUIRED: { text: "Columns needed", tone: "warn" },
  EXTRACTED: { text: "Extracted", tone: "info" },
  NEEDS_REVIEW: { text: "Needs review", tone: "warn" },
  VERIFIED: { text: "Verified", tone: "ok" },
  FAILED: { text: "Failed", tone: "bad" },
};

export const docType: Record<DocType, string> = {
  INVOICE: "Invoice",
  RECEIPT: "Receipt",
  BANK_STATEMENT: "Bank statement",
  TRANSACTION_LISTING: "Transaction listing",
  UNKNOWN: "Not detected",
};

export const uploadDocType: Record<UploadDocType, string> = {
  AUTO: "Auto-detect",
  INVOICE: docType.INVOICE,
  RECEIPT: docType.RECEIPT,
  BANK_STATEMENT: docType.BANK_STATEMENT,
  TRANSACTION_LISTING: docType.TRANSACTION_LISTING,
};

/** Fields of invoices and receipts, and how each one is entered. */
export type FieldKind = "text" | "date" | "money" | "currency";
const fieldLabels: Record<string, { text: string; kind: FieldKind }> = {
  invoice_number: { text: "Invoice number", kind: "text" },
  supplier_name: { text: "Supplier", kind: "text" },
  supplier_tax_id: { text: "Supplier tax ID", kind: "text" },
  supplier_address: { text: "Supplier address", kind: "text" },
  invoice_date: { text: "Invoice date", kind: "date" },
  due_date: { text: "Due date", kind: "date" },
  currency: { text: "Currency", kind: "currency" },
  subtotal: { text: "Subtotal", kind: "money" },
  tax: { text: "Tax", kind: "money" },
  total: { text: "Total", kind: "money" },
  po_number: { text: "PO number", kind: "text" },
  receipt_number: { text: "Receipt number", kind: "text" },
  payee_name: { text: "Paid to", kind: "text" },
  payment_date: { text: "Payment date", kind: "date" },
  amount: { text: "Amount", kind: "money" },
  payment_method: { text: "Payment method", kind: "text" },
  reference_text: { text: "Reference", kind: "text" },
  referenced_invoice_number: { text: "For invoice number", kind: "text" },
};

export function fieldLabel(name: string): { text: string; kind: FieldKind } {
  return fieldLabels[name] ?? { text: name.replaceAll("_", " "), kind: "text" };
}

export const direction: Record<Direction, string> = { DEBIT: "Debit", CREDIT: "Credit" };

export const roles: Record<Role, { text: string; description: string }> = {
  admin: {
    text: "Admin",
    description: "Does everything a reviewer can, manages users, and reopens or deletes batches.",
  },
  reviewer: {
    text: "Reviewer",
    description:
      "Creates and closes batches, and uploads, corrects, verifies and deletes documents.",
  },
  viewer: { text: "Viewer", description: "Sees everything in batches but cannot change it." },
};

/** Object.entries, keeping the key type. */
export function entries<K extends string, V>(map: Partial<Record<K, V>>): [K, V][] {
  return Object.entries(map) as [K, V][];
}

/** The types a person can choose for a file. A spreadsheet can only hold transactions. */
export function typesFor(mimeType: string): [DocType, string][] {
  const isSpreadsheet = mimeType === "text/csv" || mimeType.includes("spreadsheet");
  return entries(docType).filter(
    ([key]) => key !== "UNKNOWN" && !(isSpreadsheet && (key === "INVOICE" || key === "RECEIPT")),
  );
}
