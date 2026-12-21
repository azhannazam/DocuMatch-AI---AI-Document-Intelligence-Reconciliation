import { vi } from "vitest";
import type { Batch, BatchDetail, Document, Page, Role, User } from "../api/types";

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
  ...change,
});

export const pageOf = <T>(items: T[], total = items.length, page = 1): Page<T> => ({
  items,
  page,
  page_size: 25,
  total,
});
