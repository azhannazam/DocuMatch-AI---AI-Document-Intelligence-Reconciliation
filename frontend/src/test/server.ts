import { vi } from "vitest";
import type {
  Batch,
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
