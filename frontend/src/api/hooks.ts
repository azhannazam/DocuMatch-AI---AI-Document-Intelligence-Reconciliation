import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";
import { api, ApiError, fetchHealth } from "./client";
import type {
  Batch,
  BatchDetail,
  BatchStatus,
  Corrections,
  DateOrder,
  Direction,
  DocStatus,
  DocType,
  Document,
  DocumentDetail,
  Health,
  InvoiceRow,
  Mapping,
  MappingInput,
  Page,
  ReceiptRow,
  ReconciliationStatus,
  Role,
  TechnicalDetails,
  Transaction,
  TransactionRow,
  TransactionSource,
  User,
} from "./types";

export const keys = {
  me: ["auth", "me"] as const,
  sessionEnd: ["auth", "session-end"] as const,
  setup: ["auth", "setup"] as const,
  health: ["health"] as const,
  users: ["users"] as const,
  batches: ["batches"] as const,
  batch: (id: number) => ["batches", "detail", id] as const,
  documents: (batchId: number) => ["documents", batchId] as const,
  /** Extracted rows of a whole batch. */
  data: (batchId: number) => ["data", batchId] as const,
  /** One document, and everything that belongs to it. */
  document: (id: number) => ["document", id] as const,
  /** Matching results of a batch: summary, matches, candidates and exceptions. */
  review: (batchId: number) => ["review", batchId] as const,
  match: (id: number) => ["match", id] as const,
  exception: (id: number) => ["exception", id] as const,
  settings: ["settings"] as const,
  /** Exports of a batch. */
  exports: (batchId: number) => ["exports", batchId] as const,
  audit: ["audit"] as const,
  evaluation: ["evaluation"] as const,
};

/* ---------- Session ---------- */

export type SessionEnd = "logout" | "expired" | null;

/** Forgets everything the previous user could see. */
export function endSession(client: QueryClient, reason: SessionEnd): void {
  client.setQueryData(keys.sessionEnd, reason);
  client.setQueryData(keys.me, null);
  client.removeQueries({
    predicate: (query) => !["auth", "health"].includes(String(query.queryKey[0])),
  });
}

function startSession(client: QueryClient, user: User): void {
  client.setQueryData(keys.sessionEnd, null);
  client.setQueryData(keys.setup, { needs_setup: false });
  client.setQueryData(keys.me, user);
}

/** The signed-in user, or null when nobody is signed in. */
export function useMe() {
  return useQuery({
    queryKey: keys.me,
    queryFn: async ({ signal }) => {
      try {
        return await api<User>("/auth/me", { signal });
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return null;
        throw error;
      }
    },
  });
}

export function useSetupStatus(enabled: boolean) {
  return useQuery({
    queryKey: keys.setup,
    queryFn: ({ signal }) => api<{ needs_setup: boolean }>("/setup/status", { signal }),
    enabled,
  });
}

export function useLogin() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: { username: string; password: string }) =>
      api<User>("/auth/login", { method: "POST", body }),
    onSuccess: (user) => startSession(client, user),
  });
}

export function useSetupAdmin() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: { username: string; display_name: string; password: string }) =>
      api<User>("/setup/admin", { method: "POST", body }),
    onSuccess: (user) => startSession(client, user),
  });
}

export function useLogout() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => api<void>("/auth/logout", { method: "POST" }),
    onSuccess: () => endSession(client, "logout"),
  });
}

/* ---------- Health ---------- */

export function useHealth() {
  return useQuery({
    queryKey: keys.health,
    queryFn: ({ signal }) => fetchHealth<Health>(signal),
    // Check more often while something is wrong, so recovery shows quickly.
    refetchInterval: (query) => (query.state.data === null ? 5_000 : 30_000),
    staleTime: 0,
  });
}

/* ---------- Users ---------- */

export function useUsers(page: number) {
  return useQuery({
    queryKey: [...keys.users, page],
    queryFn: ({ signal }) =>
      api<Page<User>>("/users", { query: { page, page_size: PAGE_SIZE }, signal }),
    placeholderData: keepPreviousData,
  });
}

export function useCreateUser() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: { username: string; display_name: string; password: string; role: Role }) =>
      api<User>("/users", { method: "POST", body }),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.users }),
  });
}

export type UserChanges = Partial<{
  display_name: string;
  role: Role;
  is_active: boolean;
  password: string;
}>;

export function useUpdateUser() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...body }: UserChanges & { id: number }) =>
      api<User>(`/users/${id}`, { method: "PATCH", body }),
    onSuccess: async (user) => {
      // Changing your own account can change what you may see, or end your session.
      if (client.getQueryData<User | null>(keys.me)?.id === user.id) {
        await client.invalidateQueries({ queryKey: keys.me });
      }
      await client.invalidateQueries({ queryKey: keys.users });
    },
  });
}

/* ---------- Batches ---------- */

export const PAGE_SIZE = 25;

export type BatchFilters = { page: number; status?: BatchStatus; q?: string };

export function useBatches(filters: BatchFilters, enabled = true) {
  return useQuery({
    queryKey: [...keys.batches, "list", filters],
    queryFn: ({ signal }) =>
      api<Page<Batch>>("/batches", { query: { ...filters, page_size: PAGE_SIZE }, signal }),
    placeholderData: keepPreviousData,
    enabled,
  });
}

export function useBatch(id: number | undefined) {
  return useQuery({
    queryKey: keys.batch(id ?? 0),
    queryFn: ({ signal }) => api<BatchDetail>(`/batches/${id}`, { signal }),
    enabled: id !== undefined,
  });
}

export type BatchInput = {
  name: string;
  period_start: string | null;
  period_end: string | null;
  date_order: DateOrder;
};

export function useCreateBatch() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: BatchInput & { currency: string }) =>
      api<Batch>("/batches", { method: "POST", body }),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.batches }),
  });
}

export function useUpdateBatch(id: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: Partial<BatchInput>) =>
      api<Batch>(`/batches/${id}`, { method: "PATCH", body }),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.batches }),
  });
}

export function useBatchTransition(id: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (action: "close" | "reopen") =>
      api<Batch>(`/batches/${id}/${action}`, { method: "POST" }),
    // Also after a failure: "already closed" means the page is out of date.
    onSettled: () => client.invalidateQueries({ queryKey: keys.batches }),
  });
}

export function useDeleteBatch(id: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => api<void>(`/batches/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      // The detail query is left for the page to unmount: refetching it now would be a 404.
      client.removeQueries({ queryKey: keys.documents(id) });
      client.removeQueries({ queryKey: keys.data(id) });
      return client.invalidateQueries({ queryKey: [...keys.batches, "list"] });
    },
  });
}

/* ---------- Documents ---------- */

export type DocumentFilters = {
  page: number;
  page_size?: number;
  doc_type?: DocType;
  status?: DocStatus;
  q?: string;
};

export function useDocuments(batchId: number, filters: DocumentFilters, enabled = true) {
  return useQuery({
    queryKey: [...keys.documents(batchId), filters],
    queryFn: ({ signal }) =>
      api<Page<Document>>(`/batches/${batchId}/documents`, {
        query: { page_size: PAGE_SIZE, ...filters },
        signal,
      }),
    placeholderData: keepPreviousData,
    enabled,
  });
}

export function invalidateBatchContents(client: QueryClient, batchId: number): Promise<unknown> {
  return Promise.all([
    client.invalidateQueries({ queryKey: keys.documents(batchId) }),
    client.invalidateQueries({ queryKey: keys.data(batchId) }),
    client.invalidateQueries({ queryKey: keys.batches }),
    client.invalidateQueries({ queryKey: keys.review(batchId) }),
    client.invalidateQueries({ queryKey: ["match"] }),
    client.invalidateQueries({ queryKey: ["exception"] }),
    client.invalidateQueries({ queryKey: keys.exports(batchId) }),
  ]);
}

export function useDeleteDocument(batchId: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api<void>(`/documents/${id}`, { method: "DELETE" }),
    onSettled: () => invalidateBatchContents(client, batchId),
  });
}

const ALL_PAGE_SIZE = 200;

/** Every document of a batch in list order, for moving from one to the next. */
export function useBatchDocuments(batchId: number) {
  return useQuery({
    queryKey: [...keys.documents(batchId), "all"],
    queryFn: async ({ signal }) => {
      const items: Document[] = [];
      for (let page = 1; ; page += 1) {
        const query = { page, page_size: ALL_PAGE_SIZE };
        const next = await api<Page<Document>>(`/batches/${batchId}/documents`, { query, signal });
        items.push(...next.items);
        if (next.items.length < ALL_PAGE_SIZE) return items;
      }
    },
  });
}

/* ---------- One document ---------- */

export function useDocument(id: number | undefined) {
  return useQuery({
    queryKey: keys.document(id ?? 0),
    queryFn: ({ signal }) => api<DocumentDetail>(`/documents/${id}`, { signal }),
    enabled: id !== undefined,
  });
}

export function useTechnicalDetails(id: number, enabled: boolean) {
  return useQuery({
    queryKey: [...keys.document(id), "technical"],
    queryFn: ({ signal }) => api<TechnicalDetails>(`/documents/${id}/technical`, { signal }),
    enabled,
  });
}

export function useDocumentTransactions(id: number, page: number) {
  return useQuery({
    queryKey: [...keys.document(id), "transactions", page],
    queryFn: ({ signal }) =>
      api<Page<Transaction>>(`/documents/${id}/transactions`, {
        query: { page, page_size: PAGE_SIZE },
        signal,
      }),
    placeholderData: keepPreviousData,
  });
}

export function useMapping(id: number, sheet: string | undefined) {
  return useQuery({
    queryKey: [...keys.document(id), "mapping", sheet ?? ""],
    queryFn: ({ signal }) => api<Mapping>(`/documents/${id}/mapping`, { query: { sheet }, signal }),
  });
}

/** What a reviewer can do to a document. Each call carries the version it was based on. */
export type DocumentChange =
  | { action: "correct"; body: Corrections }
  | { action: "type"; body: { version: number; doc_type: DocType } }
  | { action: "manual"; body: { version: number; doc_type: DocType } }
  | { action: "verify" | "reprocess"; body: { version: number } }
  | { action: "mapping"; body: MappingInput };

function sendChange(id: number, { action, body }: DocumentChange): Promise<DocumentDetail> {
  switch (action) {
    case "correct":
      return api(`/documents/${id}/fields`, { method: "PATCH", body });
    case "type":
      return api(`/documents/${id}`, { method: "PATCH", body });
    case "mapping":
      return api(`/documents/${id}/mapping`, { method: "PUT", body });
    default:
      return api(`/documents/${id}/${action}`, { method: "POST", body });
  }
}

export function useChangeDocument(id: number, batchId: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (change: DocumentChange) => sendChange(id, change),
    onSuccess: async (detail) => {
      // A reload that is already running could still bring the state from before this change.
      await client.cancelQueries({ queryKey: keys.document(id), exact: true });
      client.setQueryData(keys.document(id), detail);
      void client.invalidateQueries({
        queryKey: keys.document(id),
        predicate: (query) => query.queryKey.length > 2,
      });
      void invalidateBatchContents(client, batchId);
    },
    // A conflict means that this page is out of date.
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) {
        return client.invalidateQueries({ queryKey: keys.document(id) });
      }
    },
  });
}

/* ---------- Extracted data of a batch ---------- */

export type DataFilters = {
  page: number;
  page_size?: number;
  q?: string;
  direction?: Direction;
  source_type?: TransactionSource;
  reconciliation_status?: readonly ReconciliationStatus[];
  amount_min?: string;
  amount_max?: string;
  date_from?: string;
  date_to?: string;
  include_twins?: boolean;
};
type DataRows = { invoices: InvoiceRow; receipts: ReceiptRow; transactions: TransactionRow };

export function useBatchData<K extends keyof DataRows>(
  batchId: number,
  kind: K,
  filters: DataFilters,
) {
  return useQuery({
    queryKey: [...keys.data(batchId), kind, filters],
    queryFn: ({ signal }) =>
      api<Page<DataRows[K]>>(`/batches/${batchId}/${kind}`, {
        query: { page_size: PAGE_SIZE, ...filters },
        signal,
      }),
    placeholderData: keepPreviousData,
  });
}
