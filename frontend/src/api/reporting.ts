import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, API_BASE } from "./client";
import { keys, PAGE_SIZE } from "./hooks";
import type {
  ActorType,
  AuditEntry,
  AuditVocabulary,
  ChainCheck,
  EvalDataset,
  EvalItem,
  EvalRun,
  Export,
  ExportFormat,
  Page,
} from "./types";

/* Audit log, exports and evaluation (docs/phase-4-contract.md sections 3 to 5). */

/* ---------- Audit ---------- */

export type AuditFilters = {
  page: number;
  action?: string;
  actor_type?: ActorType;
  occurred_from?: string;
  occurred_to?: string;
  batch_id?: number;
  entity_type?: string;
  entity_id?: number;
};

export function useAuditEntries(filters: AuditFilters) {
  return useQuery({
    queryKey: [...keys.audit, "list", filters],
    queryFn: ({ signal }) =>
      api<Page<AuditEntry>>("/audit", { query: { ...filters, page_size: PAGE_SIZE }, signal }),
    placeholderData: keepPreviousData,
  });
}

export function useAuditVocabulary() {
  return useQuery({
    queryKey: [...keys.audit, "actions"],
    queryFn: ({ signal }) => api<AuditVocabulary>("/audit/actions", { signal }),
    staleTime: 5 * 60_000,
  });
}

/** Recomputes the whole chain on the server. A GET, but started by a person like an action. */
export function useVerifyChain() {
  return useMutation({ mutationFn: () => api<ChainCheck>("/audit/verify") });
}

/* ---------- Exports ---------- */

const PENDING_POLL = 3_000;

export function useExports(batchId: number, page: number) {
  return useQuery({
    queryKey: [...keys.exports(batchId), page],
    queryFn: ({ signal }) =>
      api<Page<Export>>(`/batches/${batchId}/exports`, {
        query: { page, page_size: PAGE_SIZE },
        signal,
      }),
    placeholderData: keepPreviousData,
    // The event stream reports when a file is ready; this is a fallback if it is not connected.
    refetchInterval: (query) =>
      query.state.data?.items.some((item) => item.status === "PENDING") ? PENDING_POLL : false,
  });
}

export function useCreateExport(batchId: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (format: ExportFormat) =>
      api<Export>(`/batches/${batchId}/exports`, { method: "POST", body: { format } }),
    onSettled: () => client.invalidateQueries({ queryKey: keys.exports(batchId) }),
  });
}

/** A plain link: the browser downloads the file itself, with the session cookie. */
export function exportDownloadUrl(id: number): string {
  return `${API_BASE}/exports/${id}/download`;
}

/* ---------- Evaluation ---------- */

/** Enough runs to compare; older ones are rarely useful on one screen. */
export const RUNS_SHOWN = 50;
const RUNNING_POLL = 5_000;

const isRunning = (run: EvalRun | undefined) => run?.status === "RUNNING";

export function useEvalRuns() {
  return useQuery({
    queryKey: [...keys.evaluation, "runs"],
    queryFn: ({ signal }) =>
      api<Page<EvalRun>>("/evaluation/runs", {
        query: { page: 1, page_size: RUNS_SHOWN },
        signal,
      }),
    // Progress of a run is not announced as events.
    refetchInterval: (query) => (query.state.data?.items.some(isRunning) ? RUNNING_POLL : false),
  });
}

export function useEvalRun(id: number | undefined) {
  return useQuery({
    queryKey: [...keys.evaluation, "run", id ?? 0],
    queryFn: ({ signal }) => api<EvalRun>(`/evaluation/runs/${id}`, { signal }),
    enabled: id !== undefined,
    refetchInterval: (query) => (isRunning(query.state.data) ? RUNNING_POLL : false),
  });
}

/**
 * Outcomes that mean the AI got something wrong. Not NOT_FLAGGED: every document that was not sent
 * to review has it, also one with all values right.
 */
export const failedOutcomes = ["INCORRECT", "FP", "FN"] as const;

export type EvalItemFilters = { page: number; metric_group?: string; outcome?: readonly string[] };

export function useEvalItems(runId: number, filters: EvalItemFilters) {
  return useQuery({
    queryKey: [...keys.evaluation, "items", runId, filters],
    queryFn: ({ signal }) =>
      api<Page<EvalItem>>(`/evaluation/runs/${runId}/items`, {
        query: { ...filters, page_size: PAGE_SIZE },
        signal,
      }),
    placeholderData: keepPreviousData,
  });
}

export function useEvalDatasets(enabled: boolean) {
  return useQuery({
    queryKey: [...keys.evaluation, "datasets"],
    queryFn: ({ signal }) => api<EvalDataset[]>("/evaluation/datasets", { signal }),
    enabled,
  });
}

export function useStartEvalRun() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (datasetVersion: string | undefined) =>
      api<EvalRun>("/evaluation/runs", {
        method: "POST",
        body: datasetVersion ? { dataset_version: datasetVersion } : {},
      }),
    // Also after "already running": the page is out of date then.
    onSettled: () => client.invalidateQueries({ queryKey: keys.evaluation }),
  });
}
