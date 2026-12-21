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
  DocStatus,
  DocType,
  Document,
  Health,
  Page,
  Role,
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

export function useDocuments(batchId: number, filters: DocumentFilters) {
  return useQuery({
    queryKey: [...keys.documents(batchId), filters],
    queryFn: ({ signal }) =>
      api<Page<Document>>(`/batches/${batchId}/documents`, {
        query: { page_size: PAGE_SIZE, ...filters },
        signal,
      }),
    placeholderData: keepPreviousData,
  });
}

export function invalidateBatchContents(client: QueryClient, batchId: number): Promise<unknown> {
  return Promise.all([
    client.invalidateQueries({ queryKey: keys.documents(batchId) }),
    client.invalidateQueries({ queryKey: keys.batches }),
  ]);
}

export function useDeleteDocument(batchId: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => api<void>(`/documents/${id}`, { method: "DELETE" }),
    onSettled: () => invalidateBatchContents(client, batchId),
  });
}
