import { vi } from "vitest";
import type {
  AuditEntry,
  ChainCheck,
  EvalItem,
  EvalMetrics,
  EvalRun,
  Export,
  Batch,
  BatchSummary,
  BatchTransaction,
  Candidate,
  ExceptionDetail,
  ExceptionRow,
  InvoiceRow,
  Match,
  ReceiptRow,
  RuleCheck,
  BatchDetail,
  Document,
  DocumentDetail,
  Field,
  Page,
  Role,
  Transaction,
  User,
} from "../api/types";

export type Reply = { status?: number; body?: unknown; headers?: Record<string, string> };
export type Call = {
  method: string;
  path: string;
  query: URLSearchParams;
  body: unknown;
  headers: Headers;
};
type Handler = Reply | ((call: Call) => Reply | Promise<Reply>);

/** Stands in for the backend. Keys look like "GET /batches"; an unknown one fails the test's request. */
export function fakeServer(handlers: Record<string, Handler>) {
  const routes: Record<string, Handler> = {
    "GET /health": { body: { status: "ok", db: "ok", ollama: "ok" } },
    "GET /setup/status": { body: { needs_setup: false } },
    ...handlers,
  };
  const calls: Call[] = [];

  vi.stubGlobal("fetch", async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, "http://localhost");
    const call: Call = {
      method: init.method ?? "GET",
      path: url.pathname.replace("/api/v1", ""),
      query: url.searchParams,
      body: typeof init.body === "string" ? JSON.parse(init.body) : undefined,
      headers: new Headers(init.headers),
    };
    calls.push(call);
    const handler = routes[`${call.method} ${call.path}`];
    if (!handler) return new Response("no handler", { status: 500 });
    const {
      status = 200,
      body,
      headers,
    } = typeof handler === "function" ? await handler(call) : handler;
    return new Response(body === undefined ? null : JSON.stringify(body), { status, headers });
  });

  return {
    calls,
    find: (method: string, path: string) =>
      calls.filter((call) => call.method === method && call.path === path),
    on: (key: string, handler: Handler) => {
      routes[key] = handler;
    },
  };
}

export const failure = (
  status: number,
  code: string,
  message: string,
  extra: { details?: { field: string; issue: string }[]; headers?: Record<string, string> } = {},
): Reply => ({
  status,
  headers: extra.headers,
  body: { error: { code, message, details: extra.details ?? [], request_id: "r1" } },
});

export const signedOut = failure(401, "NOT_AUTHENTICATED", "Log in to continue.");

export const makeUser = (role: Role = "admin", change: Partial<User> = {}): User => ({
  id: 1,
  username: "ada",
  display_name: "Ada Okafor",
  role,
  is_active: true,
  created_at: "2026-01-02T09:00:00.000Z",
  last_login_at: null,
  ...change,
});

export const makeBatch = (change: Partial<Batch> = {}): Batch => ({
  id: 7,
  name: "January invoices",
  currency: "EUR",
  period_start: "2026-01-01",
  period_end: "2026-01-31",
  status: "OPEN",
  created_by: { id: 1, display_name: "Ada Okafor" },
  created_at: "2026-01-15T08:30:00.000Z",
  closed_at: null,
  document_count: 0,
  date_order: null,
  open_exceptions: 0,
  ...change,
});

export const makeBatchDetail = (change: Partial<BatchDetail> = {}): BatchDetail => ({
  ...makeBatch(),
  documents: { total: 0, by_type: {}, by_status: {} },
  ...change,
});

export const makeDocument = (change: Partial<Document> = {}): Document => ({
  id: 101,
  batch_id: 7,
  doc_type: "INVOICE",
  doc_type_source: "USER",
  original_filename: "inv-001.pdf",
  mime_type: "application/pdf",
  file_size_bytes: 2048,
  page_count: 2,
  status: "UPLOADED",
  error_code: null,
  error_message: null,
  uploaded_by: { id: 1, display_name: "Ada Okafor" },
  uploaded_at: "2026-01-15T08:30:00.000Z",
  version: 3,
  job: null,
  overall_confidence: null,
  ...change,
});

export const makeField = (
  name: string,
  value: string | null,
  change: Partial<Field> = {},
): Field => ({
  name,
  ai_value: value,
  final_value: value,
  confidence: null,
  is_grounded: value === null ? null : true,
  is_critical: ["invoice_number", "supplier_name", "invoice_date", "total"].includes(name),
  page: value === null ? null : 1,
  bbox: value === null ? null : [0.1, 0.2, 0.3, 0.25],
  was_corrected: false,
  issue: null,
  ...change,
});

export const makeDetail = (change: Partial<DocumentDetail> = {}): DocumentDetail => ({
  ...makeDocument({ status: "NEEDS_REVIEW" }),
  batch: { id: 7, name: "January invoices", status: "OPEN", currency: "EUR" },
  issues: [],
  fields: [
    makeField("invoice_number", "INV-1"),
    makeField("supplier_name", "Northwind Ltd"),
    makeField("invoice_date", "2026-01-20"),
    makeField("due_date", null),
    makeField("total", "1080.00", { page: 2 }),
  ],
  line_items: [
    { line_no: 1, description: "Paper", quantity: 2, unit_price: "500.00", amount: "1000.00" },
  ],
  transaction_count: 0,
  import_report: null,
  extraction: {
    model_name: "qwen2.5:7b",
    prompt_version: "p1",
    schema_version: "s1",
    attempts: 1,
  },
  pages: [1, 2].map((number) => ({
    number,
    text_source: "TEXT_LAYER",
    ocr_engine: null,
    mean_confidence: 1,
  })),
  timings: { ocr: 420, llm: 6100 },
  verified_by: null,
  verified_at: null,
  open_exceptions: [],
  is_in_approved_match: false,
  ...change,
});

export const makeTransaction = (change: Partial<Transaction> = {}): Transaction => ({
  id: 1,
  document_id: 101,
  line_no: 1,
  source_type: "BANK_STATEMENT",
  txn_date: "2026-01-20",
  value_date: null,
  description: "Northwind",
  reference: "INV-1",
  direction: "DEBIT",
  amount_minor: 108000,
  amount: "1080.00",
  balance_minor: null,
  balance: null,
  currency: "EUR",
  was_corrected: false,
  ...change,
});

export const pageOf = <T>(items: T[], total = items.length, page = 1): Page<T> => ({
  items,
  page,
  page_size: 25,
  total,
});

export const makeInvoiceRow = (change: Partial<InvoiceRow> = {}): InvoiceRow => ({
  id: 11,
  document_id: 101,
  filename: "inv-001.pdf",
  document_status: "VERIFIED",
  invoice_number: "INV-1",
  supplier_name: "Northwind Ltd",
  invoice_date: "2026-01-08",
  due_date: "2026-02-07",
  currency: "EUR",
  total_minor: 108000,
  total: "1080.00",
  reconciliation_status: "UNMATCHED",
  allocated_minor: 0,
  allocated: "0.00",
  outstanding_minor: 108000,
  outstanding: "1080.00",
  confidence: 0.92,
  ...change,
});

export const makeReceiptRow = (change: Partial<ReceiptRow> = {}): ReceiptRow => ({
  id: 31,
  document_id: 103,
  filename: "receipt.jpg",
  document_status: "VERIFIED",
  receipt_number: "R-9",
  payee_name: "Northwind Ltd",
  payment_date: "2026-01-20",
  currency: "EUR",
  amount_minor: 108000,
  amount: "1080.00",
  reconciliation_status: "UNMATCHED",
  confidence: 0.9,
  ...change,
});

export const makeTransactionRow = (change: Partial<BatchTransaction> = {}): BatchTransaction => ({
  ...makeTransaction({ id: 505, document_id: 120, description: "TRF NORTHWIND INV-1" }),
  filename: "bank.pdf",
  reconciliation_status: "UNMATCHED",
  allocated_minor: 0,
  allocated: "0.00",
  counterparty_name: "Northwind",
  ai_hint: null,
  twin_of: null,
  ...change,
});

export const gate = (rule: string, passed = true, detail = ""): RuleCheck => ({
  rule,
  passed,
  detail,
  is_gate: true,
});

export const passingChecks: RuleCheck[] = [
  gate("CURRENCY_EQUAL", true, "EUR"),
  gate("AMOUNT_EQUAL", true, "1080.00 = 1080.00"),
  gate("DATE_WINDOW", true, "12 days after the invoice date"),
  gate("IDENTIFIER_OR_SUPPLIER", true, "invoice number found in the reference"),
];

export const makeMatch = (change: Partial<Match> = {}): Match => ({
  id: 900,
  batch_id: 7,
  match_type: "ONE_TO_ONE",
  origin: "ENGINE",
  status: "SUGGESTED",
  score: 72,
  score_breakdown: { amount: 40, identifier: 0, supplier: 22, date: 10, receipt: 0, total: 72 },
  rule_checks: [
    ...passingChecks,
    { rule: "SCORE", passed: false, detail: "72 is below 85", is_gate: false },
  ],
  all_gates_passed: true,
  ai_rationale: null,
  invoices: [{ ...makeInvoiceRow(), allocated_here_minor: 108000, allocated_here: "1080.00" }],
  transactions: [
    { ...makeTransactionRow(), allocated_here_minor: 108000, allocated_here: "1080.00" },
  ],
  receipts: [],
  difference_minor: 0,
  difference: "0.00",
  decided_by: null,
  decided_at: null,
  decision_note: null,
  created_at: "2026-02-02T09:05:11.000Z",
  ...change,
});

export const makeCandidate = (change: Partial<Candidate> = {}): Candidate => ({
  transaction: makeTransactionRow(),
  remaining_minor: 108000,
  remaining: "1080.00",
  checks: passingChecks,
  score: { amount: 40, identifier: 35, supplier: 15, date: 10, receipt: 0, total: 100 },
  all_gates_passed: true,
  was_rejected: false,
  ...change,
});

export const makeSummary = (change: Partial<BatchSummary> = {}): BatchSummary => ({
  documents: { total: 3, by_type: { INVOICE: 2 }, needs_review: 1, failed: 0, in_progress: 0 },
  invoices: {
    total: 2,
    reconciled: 1,
    suggested: 1,
    partially_matched: 0,
    unmatched: 0,
    total_minor: 208000,
    reconciled_minor: 108000,
  },
  transactions: {
    total: 4,
    debits: 3,
    reconciled: 1,
    suggested: 1,
    partially_matched: 0,
    unmatched_debits: 1,
    twins: 0,
    only_in_statement: 0,
    only_in_listing: 0,
  },
  receipts: { total: 0, linked: 0 },
  matches: { auto_matched: 1, approved: 0, suggested: 1, rejected: 0 },
  exceptions: { open: 2, by_type: { MISSING_INVOICE: 2 }, by_severity: { MEDIUM: 2 } },
  matching: {
    last_run: {
      id: 1,
      status: "SUCCEEDED",
      started_by: { id: 1, display_name: "Ada Okafor" },
      started_at: "2026-02-02T09:05:00.000Z",
      finished_at: "2026-02-02T09:05:11.000Z",
      stats: {
        auto_matched: 1,
        suggested: 1,
        kept: 0,
        exceptions_open: 2,
        ai_available: true,
        duration_ms: 11000,
      },
    },
    is_stale: false,
    job: null,
  },
  ...change,
});

/** A summary of a batch in which matching has never run. */
export const neverMatched = (): BatchSummary =>
  makeSummary({
    invoices: {
      ...makeSummary().invoices,
      reconciled: 0,
      suggested: 0,
      unmatched: 2,
      reconciled_minor: 0,
    },
    matches: { auto_matched: 0, approved: 0, suggested: 0, rejected: 0 },
    exceptions: { open: 0, by_type: {}, by_severity: {} },
    matching: { last_run: null, is_stale: false, job: null },
  });

export const makeExceptionRow = (change: Partial<ExceptionRow> = {}): ExceptionRow => ({
  id: 33,
  batch_id: 7,
  exception_type: "DUPLICATE_INVOICE",
  rule_code: "DUP-1",
  severity: "HIGH",
  message: "INV-1 of Northwind Ltd appears twice.",
  entity_type: "INVOICE",
  entity_id: 12,
  related_entity_type: "INVOICE",
  related_entity_id: 11,
  document_id: 102,
  status: "OPEN",
  resolution_note: null,
  resolved_by: null,
  resolved_at: null,
  created_at: "2026-02-02T09:05:11.000Z",
  ...change,
});

export const makeExceptionDetail = (change: Partial<ExceptionDetail> = {}): ExceptionDetail => ({
  ...makeExceptionRow(),
  evidence: { invoice_number: "INV-1", total_minor: 108000, total: "1080.00" },
  rule_description: "Two invoices have the same supplier and the same invoice number.",
  documents: [makeDocument(), makeDocument({ id: 102, original_filename: "inv-001-copy.pdf" })],
  invoices: [
    makeInvoiceRow(),
    makeInvoiceRow({ id: 12, document_id: 102, filename: "inv-001-copy.pdf" }),
  ],
  receipts: [],
  transactions: [],
  match: null,
  ...change,
});

export const makeAuditEntry = (change: Partial<AuditEntry> = {}): AuditEntry => ({
  id: 120,
  occurred_at: "2026-02-02T09:05:11.000Z",
  actor_type: "USER",
  actor: { id: 1, display_name: "Ada Okafor" },
  action: "BATCH_UPDATED",
  entity_type: "batch",
  entity_id: 7,
  batch_id: 7,
  batch_name: "January invoices",
  before: { name: "Jan", currency: "EUR" },
  after: { name: "January invoices", currency: "EUR" },
  metadata: null,
  entry_hash: "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90",
  prev_hash: "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c4b5a69788796a5b4c3d2e1f0",
  ...change,
});

export const makeChainCheck = (change: Partial<ChainCheck> = {}): ChainCheck => ({
  valid: true,
  entries: 1234,
  total_entries: 1234,
  head_hash: "ffee0011ffee0011ffee0011ffee0011ffee0011ffee0011ffee0011ffee0011",
  first_invalid_id: null,
  checked_at: "2026-02-03T10:00:00Z",
  ...change,
});

export const makeExport = (change: Partial<Export> = {}): Export => ({
  id: 41,
  batch_id: 7,
  format: "XLSX",
  status: "READY",
  created_by: { id: 1, display_name: "Ada Okafor" },
  created_at: "2026-02-03T10:00:00.000Z",
  finished_at: "2026-02-03T10:00:04.000Z",
  error_message: null,
  file_size_bytes: 48_128,
  ...change,
});

const metric = (numerator: number, denominator: number) => ({
  value: denominator === 0 ? null : numerator / denominator,
  numerator,
  denominator,
});

export const makeMetrics = (change: Partial<EvalMetrics> = {}): EvalMetrics => ({
  invoice_number: metric(92, 100),
  total_amount: metric(95, 100),
  invoice_date: metric(97, 100),
  supplier_name: metric(99, 100),
  duplicates: { ...metric(8, 10), precision: 0.8, recall: 0.8, tp: 8, fp: 2, fn: 2 },
  matching: {
    ...metric(86, 100),
    precision: 0.9,
    recall: 0.88,
    auto_precision: 0.96,
    auto_pairs: 50,
    wrong_auto_pairs: 2,
    duplicate_mixups: 3,
    partial_multi: 1,
  },
  human_review: { ...metric(31, 122), by_status: { NEEDS_REVIEW: 29, FAILED: 2 } },
  review_usefulness: metric(6, 8),
  ...change,
});

export const makeEvalRun = (change: Partial<EvalRun> = {}): EvalRun => ({
  id: 3,
  status: "SUCCEEDED",
  dataset_name: "documatch-synthetic",
  dataset_version: "v1",
  model_name: "qwen2.5:7b",
  prompt_version: "invoice_v3+receipt_v2",
  ocr_engine: "tesseract",
  git_commit: "bae646b",
  n_documents: 122,
  started_at: "2026-12-01T09:00:00.000Z",
  finished_at: "2026-12-01T09:42:00.000Z",
  progress: null,
  metrics: makeMetrics(),
  environment: { cpu: "Ryzen 7 5800X", ram_gb: 32, gpu: "RTX 3060", os: "Windows 11" },
  error_message: null,
  source: "APP",
  ...change,
});

export const makeEvalItem = (change: Partial<EvalItem> = {}): EvalItem => ({
  id: 1,
  metric_group: "INVOICE_NUMBER",
  item_key: "invoices/inv-017.pdf",
  expected: "NW-2026-0042",
  actual: "NW-2026-OO42",
  outcome: "INCORRECT",
  ...change,
});
