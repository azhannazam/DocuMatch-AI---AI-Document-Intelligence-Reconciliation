import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";
import { api, ApiError } from "./client";
import { invalidateBatchContents, keys } from "./hooks";
import type {
  BatchSummary,
  BatchTransaction,
  Candidate,
  ExceptionDetail,
  ExceptionRow,
  ExceptionStatus,
  InvoiceRow,
  JobOut,
  Match,
  MatchDetail,
  MatchStatus,
  NewMatch,
  ReceiptRow,
  Page,
  Settings,
  Severity,
} from "./types";

/* Matching, exceptions and settings (docs/phase-3-contract.md section 7). */

/** Everything a decision can change: lists, counts, and the documents' open exceptions. */
export function invalidateReview(client: QueryClient, batchId: number): Promise<unknown> {
  return Promise.all([
    invalidateBatchContents(client, batchId),
    client.invalidateQueries({ queryKey: ["document"] }),
  ]);
}

/** 404 and 409 mean that someone else changed or decided it first. */
export const isConflict = (error: unknown): boolean =>
  error instanceof ApiError && (error.status === 404 || error.status === 409);

/* ---------- Summary and runs ---------- */

export function useBatchSummary(batchId: number) {
  return useQuery({
    queryKey: [...keys.review(batchId), "summary"],
    queryFn: ({ signal }) => api<BatchSummary>(`/batches/${batchId}/summary`, { signal }),
    // The event stream reports changes, but not the progress of a run.
    refetchInterval: (query) => (query.state.data?.matching.job ? 2_000 : false),
  });
}

export function useStartRun(batchId: number, kind: "matching" | "validation") {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => api<JobOut>(`/batches/${batchId}/${kind}-runs`, { method: "POST" }),
    // Also after a refusal such as "already running": the page is out of date then.
    onSettled: () => invalidateBatchContents(client, batchId),
  });
}

/* ---------- Matches ---------- */

export type MatchFilters = {
  page: number;
  status: readonly MatchStatus[];
  q?: string;
  amount_min?: string;
  amount_max?: string;
  date_from?: string;
  date_to?: string;
  score_min?: string;
  score_max?: string;
};

export function useMatches(batchId: number, filters: MatchFilters) {
  return useQuery({
    queryKey: [...keys.review(batchId), "matches", filters],
    queryFn: ({ signal }) =>
      api<Page<Match>>(`/batches/${batchId}/matches`, {
        query: { page_size: 25, ...filters },
        signal,
      }),
    placeholderData: keepPreviousData,
  });
}

export function useMatch(id: number | undefined) {
  return useQuery({
    queryKey: keys.match(id ?? 0),
    queryFn: ({ signal }) => api<MatchDetail>(`/matches/${id}`, { signal }),
    enabled: id !== undefined,
  });
}

export function useCandidates(batchId: number, invoiceId: number | undefined) {
  return useQuery({
    queryKey: [...keys.review(batchId), "candidates", invoiceId],
    queryFn: ({ signal }) =>
      api<Candidate[]>(`/batches/${batchId}/candidates`, {
        query: { invoice_id: invoiceId },
        signal,
      }),
    enabled: invoiceId !== undefined,
  });
}

export type MatchDecision =
  | { action: "approve"; id: number; note?: string }
  | { action: "reject"; id: number; note: string }
  /** `status` is what the reviewer saw: the server refuses if the match changed meanwhile. */
  | { action: "unmatch"; id: number; status: MatchStatus };

function sendDecision(decision: MatchDecision): Promise<Match | undefined> {
  if (decision.action === "unmatch") {
    const query = new URLSearchParams({ status: decision.status });
    return api<undefined>(`/matches/${decision.id}?${query}`, { method: "DELETE" });
  }
  const { action, id, note } = decision;
  return api<Match>(`/matches/${id}/${action}`, { method: "POST", body: note ? { note } : {} });
}

/** Waits for the server: decisions about money are never shown before they are stored. */
export function useDecideMatch(batchId: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: sendDecision,
    onSuccess: () => void invalidateReview(client, batchId),
    onError: (error) => {
      // A justification is asked for; nothing changed on the server.
      if (error instanceof ApiError && error.status === 422) return;
      void invalidateReview(client, batchId);
    },
  });
}

export function useCreateMatch(batchId: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: NewMatch) =>
      api<Match>(`/batches/${batchId}/matches`, { method: "POST", body }),
    onSuccess: () => void invalidateReview(client, batchId),
    onError: (error) => {
      if (isConflict(error)) void invalidateReview(client, batchId);
    },
  });
}

/* ---------- Exceptions ---------- */

export type ExceptionFilters = {
  page: number;
  page_size?: number;
  status?: readonly ExceptionStatus[];
  severity?: readonly Severity[];
  type?: readonly string[];
  q?: string;
};

export const EXCEPTION_PAGE_SIZE = 50;

export function useExceptions(batchId: number, filters: ExceptionFilters, enabled = true) {
  return useQuery({
    queryKey: [...keys.review(batchId), "exceptions", filters],
    queryFn: ({ signal }) =>
      api<Page<ExceptionRow>>(`/batches/${batchId}/exceptions`, {
        query: { page_size: EXCEPTION_PAGE_SIZE, ...filters },
        signal,
      }),
    placeholderData: keepPreviousData,
    enabled,
  });
}

export function useException(id: number | undefined) {
  return useQuery({
    queryKey: keys.exception(id ?? 0),
    queryFn: ({ signal }) => api<ExceptionDetail>(`/exceptions/${id}`, { signal }),
    enabled: id !== undefined,
  });
}

export type ExceptionAction = "approve" | "reject" | "reopen";

export function useDecideException(batchId: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, action, note }: { id: number; action: ExceptionAction; note: string }) =>
      api<ExceptionDetail>(`/exceptions/${id}/${action}`, { method: "POST", body: { note } }),
    onSuccess: (detail) => {
      client.setQueryData(keys.exception(detail.id), detail);
      void invalidateReview(client, batchId);
    },
    onError: () => void invalidateReview(client, batchId),
  });
}

export const MAX_BULK = 200;

export function useDecideExceptions(batchId: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: { ids: number[]; decision: "APPROVE" | "REJECT"; note: string }) =>
      api<{ decided: number }>(`/batches/${batchId}/exceptions/decide`, { method: "POST", body }),
    onSettled: () => invalidateReview(client, batchId),
  });
}

/* ---------- Settings ---------- */

export function useSettings(enabled: boolean) {
  return useQuery({
    queryKey: keys.settings,
    queryFn: ({ signal }) => api<Settings>("/settings", { signal }),
    enabled,
  });
}

export function useSaveSettings() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: Partial<Settings>) => api<Settings>("/settings", { method: "PUT", body }),
    onSuccess: (settings) => {
      client.setQueryData(keys.settings, settings);
      // Open batches are out of date now.
      void client.invalidateQueries({ queryKey: ["review"] });
      void client.invalidateQueries({ queryKey: keys.batches });
    },
  });
}

/* ---------- Closing a batch ---------- */

export function useCloseBatch(batchId: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (acknowledge: boolean) =>
      api(`/batches/${batchId}/close`, {
        method: "POST",
        body: { acknowledge_open_exceptions: acknowledge },
      }),
    onSettled: () => invalidateBatchContents(client, batchId),
  });
}

/* ---------- One row of a batch ---------- */

type Rows = { invoices: InvoiceRow; receipts: ReceiptRow; transactions: BatchTransaction };
const ROW_PAGE_SIZE = 200;

/** Finds an invoice, receipt or transaction by id, for pages that are opened from a link. */
export function useBatchRow<K extends keyof Rows>(
  batchId: number,
  kind: K,
  id: number | undefined,
) {
  return useQuery({
    queryKey: [...keys.data(batchId), kind, "row", id],
    queryFn: async ({ signal }) => {
      for (let page = 1; ; page += 1) {
        const query = { page, page_size: ROW_PAGE_SIZE, include_twins: true };
        const next = await api<Page<Rows[K]>>(`/batches/${batchId}/${kind}`, { query, signal });
        const found = next.items.find((row) => row.id === id);
        if (found) return found;
        if (next.items.length < ROW_PAGE_SIZE) return null;
      }
    },
    enabled: id !== undefined,
  });
}
