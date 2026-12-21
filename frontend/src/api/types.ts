// Mirrors docs/api-contract.md.
export type Role = "admin" | "reviewer" | "viewer";

export type User = {
  id: number;
  username: string;
  display_name: string;
  role: Role;
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
};

export type UserRef = { id: number; display_name: string };

export type BatchStatus = "OPEN" | "PROCESSING" | "READY_FOR_REVIEW" | "CLOSED";

export type Batch = {
  id: number;
  name: string;
  currency: string;
  period_start: string | null;
  period_end: string | null;
  status: BatchStatus;
  created_by: UserRef;
  created_at: string;
  closed_at: string | null;
  document_count: number;
};

export type DocType = "INVOICE" | "RECEIPT" | "BANK_STATEMENT" | "TRANSACTION_LISTING" | "UNKNOWN";
export type UploadDocType = "AUTO" | Exclude<DocType, "UNKNOWN">;

export type DocStatus =
  | "UPLOADED"
  | "QUEUED"
  | "OCR_RUNNING"
  | "EXTRACTING"
  | "MAPPING_REQUIRED"
  | "EXTRACTED"
  | "NEEDS_REVIEW"
  | "VERIFIED"
  | "FAILED";

export type Document = {
  id: number;
  batch_id: number;
  doc_type: DocType;
  doc_type_source: "AUTO" | "USER";
  original_filename: string;
  mime_type: string;
  file_size_bytes: number;
  page_count: number | null;
  status: DocStatus;
  error_code: string | null;
  error_message: string | null;
  uploaded_by: UserRef;
  uploaded_at: string;
};

export type BatchDetail = Batch & {
  documents: {
    total: number;
    by_type: Partial<Record<DocType, number>>;
    by_status: Partial<Record<DocStatus, number>>;
  };
};

export type Page<T> = { items: T[]; page: number; page_size: number; total: number };

export type Health = {
  status: "ok" | "degraded" | "error";
  db: "ok" | "error";
  ollama?: "ok" | "unavailable";
  model?: string;
  model_present?: boolean;
  max_upload_mb?: number;
};

export type UploadResult = {
  accepted: { document_id: number; filename: string; status: DocStatus; job_id: number | null }[];
  rejected: { filename: string; code: string; message: string }[];
};

export type ErrorDetail = { field: string; issue: string };
