// Mirrors docs/api-contract.md, docs/phase-2-contract.md and docs/phase-3-contract.md.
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

/** How 03/04/2026 is read: day first, month first, or null to ask in review. */
export type DateOrder = "DMY" | "MDY" | null;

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
  date_order: DateOrder;
  open_exceptions: number;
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

/** The latest job of a document, while it is queued or running. */
export type JobRef = {
  id: number;
  status: "QUEUED" | "RUNNING";
  /** 0 to 1. */
  progress: number;
  run_after: string;
  attempts: number;
  /** Why the last attempt failed, when this one is a retry. */
  last_error: string | null;
};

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
  version: number;
  job: JobRef | null;
  /** 0 to 1. Null for documents read before confidence was measured. */
  overall_confidence: number | null;
};

/** Left, top, right and bottom as fractions of the page. */
export type Box = [number, number, number, number];

export type Field = {
  name: string;
  ai_value: string | null;
  final_value: string | null;
  /** 0 to 1, or null when it was not measured. */
  confidence: number | null;
  is_grounded: boolean | null;
  is_critical: boolean;
  page: number | null;
  bbox: Box | null;
  was_corrected: boolean;
  issue: string | null;
};

export type LineItemInput = {
  description: string | null;
  quantity: number | null;
  unit_price: string | null;
  amount: string | null;
};
export type LineItem = LineItemInput & { line_no: number };

export type Direction = "DEBIT" | "CREDIT";
export type TransactionSource = "BANK_STATEMENT" | "TRANSACTION_LISTING";

export type Transaction = {
  id: number;
  document_id: number;
  line_no: number;
  source_type: TransactionSource;
  txn_date: string;
  value_date: string | null;
  description: string;
  reference: string | null;
  direction: Direction;
  amount_minor: number;
  amount: string;
  balance_minor: number | null;
  balance: string | null;
  currency: string;
  was_corrected: boolean;
};

export type ImportReport = { imported: number; skipped: { row: number; reason: string }[] };

export type PageInfo = {
  number: number;
  text_source: "TEXT_LAYER" | "OCR";
  ocr_engine: "PADDLEOCR" | "TESSERACT" | null;
  mean_confidence: number | null;
};

export type DocumentDetail = Document & {
  batch: { id: number; name: string; status: BatchStatus; currency: string };
  issues: string[];
  fields: Field[];
  line_items: LineItem[];
  transaction_count: number;
  import_report: ImportReport | null;
  extraction: {
    model_name: string;
    prompt_version: string;
    schema_version: string;
    attempts: number;
  } | null;
  pages: PageInfo[];
  timings: Record<string, number>;
  verified_by: UserRef | null;
  verified_at: string | null;
  open_exceptions: ExceptionRow[];
  /** A record of this document is in an approved match, so values that matter cannot change. */
  is_in_approved_match: boolean;
};

export type TechnicalDetails = {
  pages: { number: number; text: string }[];
  runs: {
    attempt: number;
    status: string;
    model_name: string;
    prompt_version: string;
    schema_version: string;
    raw_response: string | null;
    error_detail: string | null;
    duration_ms: number | null;
    is_current: boolean;
    created_at: string;
  }[];
};

export type TransactionChange = {
  id: number;
  txn_date?: string;
  description?: string;
  reference?: string | null;
  direction?: Direction;
  amount?: string;
  value_date?: string | null;
  /** May be negative. */
  balance?: string | null;
};

export type NewTransaction = {
  txn_date: string;
  description: string;
  direction: Direction;
  amount: string;
  reference?: string;
  value_date?: string;
  balance?: string;
  /** The transaction that will follow the new one. Without it, the new one goes to the end. */
  before_id?: number;
};

export type Corrections = {
  version: number;
  fields?: { name: string; value: string | null }[];
  line_items?: LineItemInput[];
  transactions?: TransactionChange[];
  new_transactions?: NewTransaction[];
  deleted_transactions?: number[];
};

export type Mapping = {
  sheets: string[];
  sheet: string;
  header_row: number;
  headers: string[];
  preview: { row: number; cells: string[] }[];
  /** Target to header. */
  columns: Record<string, string>;
  date_format: string | null;
  amount_style: string | null;
  negative_is_debit: boolean;
  unclear: string[];
  profile_name: string | null;
};

export type MappingInput = {
  version: number;
  sheet: string;
  columns: Record<string, string>;
  date_format: string;
  amount_style: string;
  negative_is_debit: boolean;
  save_as_profile?: string;
};

export type InvoiceRow = {
  id: number;
  document_id: number;
  filename: string;
  document_status: DocStatus;
  invoice_number: string | null;
  supplier_name: string | null;
  invoice_date: string | null;
  due_date: string | null;
  currency: string | null;
  total_minor: number | null;
  total: string | null;
  reconciliation_status: ReconciliationStatus;
  allocated_minor: number;
  allocated: string;
  outstanding_minor: number | null;
  outstanding: string | null;
  confidence: number | null;
};

export type ReceiptRow = {
  id: number;
  document_id: number;
  filename: string;
  document_status: DocStatus;
  receipt_number: string | null;
  payee_name: string | null;
  payment_date: string | null;
  currency: string | null;
  amount_minor: number | null;
  amount: string | null;
  reconciliation_status: ReconciliationStatus;
  confidence: number | null;
};

export type TransactionRow = Transaction & {
  filename: string;
  reconciliation_status: ReconciliationStatus;
  allocated_minor: number;
  allocated: string;
  counterparty_name: string | null;
  /** What the AI read in the description. It only helps to find candidates. */
  ai_hint: { counterparty: string | null; references: string[] } | null;
  /** The line of the other source that stands for this payment. */
  twin_of: number | null;
};
/** The contract's name for a transaction row of a batch. */
export type BatchTransaction = TransactionRow;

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

/* ---------- Phase 3: matching and exceptions ---------- */

export type ReconciliationStatus =
  "UNMATCHED" | "SUGGESTED" | "PARTIALLY_MATCHED" | "RECONCILED" | "EXCLUDED";
export type MatchStatus = "SUGGESTED" | "AUTO_MATCHED" | "APPROVED" | "REJECTED";
export type MatchType = "ONE_TO_ONE" | "ONE_TO_MANY" | "MANY_TO_ONE";

export type RuleCheck = { rule: string; passed: boolean; detail: string; is_gate: boolean };
export type ScoreBreakdown = {
  amount: number;
  identifier: number;
  supplier: number;
  date: number;
  receipt: number;
  total: number;
};

export type MatchInvoice = InvoiceRow & { allocated_here_minor: number; allocated_here: string };
export type MatchTransaction = BatchTransaction & {
  allocated_here_minor: number;
  allocated_here: string;
};

export type Match = {
  id: number;
  batch_id: number;
  match_type: MatchType;
  origin: "ENGINE" | "MANUAL";
  status: MatchStatus;
  score: number | null;
  score_breakdown: ScoreBreakdown | null;
  rule_checks: RuleCheck[];
  all_gates_passed: boolean;
  ai_rationale: string | null;
  invoices: MatchInvoice[];
  transactions: MatchTransaction[];
  receipts: ReceiptRow[];
  /** Payments minus what the invoices owe. */
  difference_minor: number;
  difference: string;
  decided_by: UserRef | null;
  decided_at: string | null;
  decision_note: string | null;
  created_at: string;
};

export type Candidate = {
  transaction: BatchTransaction;
  remaining_minor: number;
  remaining: string;
  checks: RuleCheck[];
  score: ScoreBreakdown;
  all_gates_passed: boolean;
  was_rejected: boolean;
};

export type MatchDetail = Match & { candidates: Candidate[] };

export type Severity = "LOW" | "MEDIUM" | "HIGH";
export type ExceptionStatus = "OPEN" | "APPROVED" | "REJECTED" | "RESOLVED";
export type ExceptionType =
  | "DUPLICATE_INVOICE"
  | "DUPLICATE_PAYMENT"
  | "AMOUNT_MISMATCH"
  | "ARITHMETIC_MISMATCH"
  | "MISSING_PAYMENT"
  | "MISSING_INVOICE"
  | "MISSING_RECEIPT"
  | "SUSPICIOUS_TRANSACTION"
  | "LOW_CONFIDENCE_EXTRACTION"
  | "EXTRACTION_FAILED"
  | "DATE_ANOMALY"
  | "CURRENCY_MISMATCH";

export type ExceptionRow = {
  id: number;
  batch_id: number;
  exception_type: string;
  rule_code: string;
  severity: Severity;
  message: string;
  entity_type: string;
  entity_id: number;
  related_entity_type: string | null;
  related_entity_id: number | null;
  /** To open the subject, when there is one. */
  document_id: number | null;
  status: ExceptionStatus;
  resolution_note: string | null;
  resolved_by: UserRef | null;
  resolved_at: string | null;
  created_at: string;
};

export type ExceptionDetail = ExceptionRow & {
  evidence: Record<string, unknown>;
  rule_description: string;
  documents: Document[];
  invoices: InvoiceRow[];
  receipts: ReceiptRow[];
  transactions: BatchTransaction[];
  match: Match | null;
};

export type JobOut = {
  id: number;
  job_type: string;
  status: "QUEUED" | "RUNNING" | "SUCCEEDED" | "FAILED" | "CANCELLED";
  /** 0 to 1. */
  progress: number;
  attempts: number;
  last_error: string | null;
  batch_id: number | null;
};

export type MatchingRun = {
  id: number;
  status: "RUNNING" | "SUCCEEDED" | "FAILED";
  started_by: UserRef | null;
  started_at: string;
  finished_at: string | null;
  stats: {
    auto_matched: number;
    suggested: number;
    kept: number;
    exceptions_open: number;
    /** Null when the model was not needed. */
    ai_available: boolean | null;
    duration_ms: number;
  } | null;
};

export type BatchSummary = {
  documents: {
    total: number;
    by_type: Partial<Record<DocType, number>>;
    needs_review: number;
    failed: number;
    in_progress: number;
  };
  /** Money in the batch currency only. */
  invoices: {
    total: number;
    reconciled: number;
    suggested: number;
    partially_matched: number;
    unmatched: number;
    total_minor: number;
    reconciled_minor: number;
  };
  transactions: {
    total: number;
    debits: number;
    reconciled: number;
    suggested: number;
    partially_matched: number;
    unmatched_debits: number;
    twins: number;
    only_in_statement: number;
    only_in_listing: number;
  };
  receipts: { total: number; linked: number };
  matches: { auto_matched: number; approved: number; suggested: number; rejected: number };
  exceptions: {
    open: number;
    by_type: Record<string, number>;
    by_severity: Partial<Record<Severity, number>>;
  };
  matching: { last_run: MatchingRun | null; is_stale: boolean; job: JobOut | null };
};

export type Settings = {
  review_confidence_threshold: number;
  amount_tolerance_minor: number;
  payment_window_days_before: number;
  payment_window_days_after: number;
  auto_match_min_score: number;
  auto_match_min_margin: number;
  supplier_similarity_min: number;
  require_approval_for_auto_matches: boolean;
  expect_receipts: boolean;
  round_amount_threshold_minor: number;
  duplicate_payment_window_days: number;
  suspicious_rules: string[];
};

export type Allocation = { invoice_id: number; bank_transaction_id: number; amount_minor: number };

export type NewMatch = {
  invoice_ids: number[];
  bank_transaction_ids: number[];
  receipt_ids?: number[];
  allocations?: Allocation[];
  justification?: string;
};
