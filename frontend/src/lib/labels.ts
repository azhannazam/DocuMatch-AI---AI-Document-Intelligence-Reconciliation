import type { BatchStatus, DocStatus, DocType, Role, UploadDocType } from "../api/types";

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
  OCR_RUNNING: { text: "Reading text", tone: "info" },
  EXTRACTING: { text: "Extracting", tone: "info" },
  MAPPING_REQUIRED: { text: "Needs column mapping", tone: "warn" },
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
  UNKNOWN: "Not detected yet",
};

export const uploadDocType: Record<UploadDocType, string> = {
  AUTO: "Auto-detect",
  INVOICE: docType.INVOICE,
  RECEIPT: docType.RECEIPT,
  BANK_STATEMENT: docType.BANK_STATEMENT,
  TRANSACTION_LISTING: docType.TRANSACTION_LISTING,
};

export const roles: Record<Role, { text: string; description: string }> = {
  admin: {
    text: "Admin",
    description: "Does everything a reviewer can, manages users, and reopens or deletes batches.",
  },
  reviewer: {
    text: "Reviewer",
    description: "Creates and closes batches, and uploads and deletes documents.",
  },
  viewer: { text: "Viewer", description: "Sees everything in batches but cannot change it." },
};

/** Object.entries, keeping the key type. */
export function entries<K extends string, V>(map: Partial<Record<K, V>>): [K, V][] {
  return Object.entries(map) as [K, V][];
}
