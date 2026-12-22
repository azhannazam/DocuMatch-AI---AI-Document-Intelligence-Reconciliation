import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { countRunning, isRunning } from "../lib/processing";
import { batchEventsUrl } from "./client";
import { invalidateBatchContents, keys } from "./hooks";
import type { BatchDetail, DocStatus } from "./types";

const RELOAD_EVERY = 1_000;
const POLL_EVERY = 3_000;
const RECONNECT_AFTER = 5_000;

type ChangeEvent = { document_id: number | null; status?: DocStatus };

/** Phase 4 adds changes that are not about documents. Their exact form is open, so accept several. */
const KIND_FIELDS = ["kind", "type", "entity", "entity_type", "scope", "topic"] as const;

export function changeKind(event: Record<string, unknown>): "export" | "evaluation" | null {
  const values = KIND_FIELDS.map((field) => event[field]).filter(
    (value): value is string => typeof value === "string",
  );
  if (values.some((value) => value === "evaluation" || value === "eval_run")) return "evaluation";
  if (values.includes("export") || typeof event.export_id === "number") return "export";
  return null;
}

/**
 * Reloads what the server reports as changed in a batch. Events only say what to reload, so many of
 * them in a short time become one reload. Returns a function that ends the connection.
 */
export function connectLiveUpdates(client: QueryClient, batchId: number): () => void {
  let source: EventSource | undefined;
  let connected = false;
  let closed = false;
  let reconnectTimer: ReturnType<typeof setTimeout> | undefined;
  let reloadTimer: ReturnType<typeof setTimeout> | undefined;
  let reloading = false;
  let lastReload = 0;
  /** Document id to whether more than its progress changed. */
  let changed = new Map<number, boolean>();
  let everything = false;
  let exportsChanged = false;
  let evaluationChanged = false;

  const hasChanges = () => everything || changed.size > 0 || exportsChanged || evaluationChanged;

  const scheduleReload = () => {
    // The next reload starts only after the previous one is complete, so slow ones cannot pile up.
    if (closed || reloading || reloadTimer !== undefined) return;
    const wait = Math.max(50, lastReload + RELOAD_EVERY - Date.now());
    reloadTimer = setTimeout(() => void reload(), wait);
  };

  const reload = async () => {
    reloadTimer = undefined;
    reloading = true;
    lastReload = Date.now();
    const documents = changed;
    const settled = everything || [...documents.values()].some(Boolean);
    const work: Promise<unknown>[] = [];
    if (exportsChanged) work.push(client.invalidateQueries({ queryKey: keys.exports(batchId) }));
    if (evaluationChanged) work.push(client.invalidateQueries({ queryKey: keys.evaluation }));
    // Changes to exports or evaluation runs alone leave the documents as they are.
    if (everything || documents.size > 0) {
      if (everything) work.push(client.invalidateQueries({ queryKey: ["document"] }));
      else {
        for (const [id, whole] of documents) {
          work.push(client.invalidateQueries({ queryKey: keys.document(id), exact: !whole }));
        }
      }
      if (settled) work.push(invalidateBatchContents(client, batchId));
      else {
        work.push(client.invalidateQueries({ queryKey: keys.documents(batchId) }));
        work.push(client.invalidateQueries({ queryKey: keys.batches }));
      }
    }
    exportsChanged = false;
    evaluationChanged = false;
    changed = new Map();
    everything = false;
    await Promise.allSettled(work);
    reloading = false;
    if (hasChanges()) scheduleReload();
  };

  const reloadEverything = () => {
    everything = true;
    scheduleReload();
  };

  const disconnect = () => {
    clearTimeout(reconnectTimer);
    source?.close();
    source = undefined;
    connected = false;
  };

  const connect = () => {
    disconnect();
    const opened = new EventSource(batchEventsUrl(batchId));
    source = opened;
    opened.addEventListener("open", () => {
      connected = true;
      // Changes made while there was no connection were not reported.
      reloadEverything();
    });
    opened.addEventListener("error", () => {
      connected = false;
      // The browser retries a dropped connection itself, but gives up after an error response.
      if (opened.readyState === EventSource.CLOSED) {
        clearTimeout(reconnectTimer);
        reconnectTimer = setTimeout(connect, RECONNECT_AFTER);
      }
    });
    opened.addEventListener("change", (message: MessageEvent<string>) => {
      const data = JSON.parse(message.data) as ChangeEvent & Record<string, unknown>;
      const kind = changeKind(data);
      if (kind === "export") exportsChanged = true;
      if (kind === "evaluation") evaluationChanged = true;
      if (kind !== null && typeof data.document_id !== "number") {
        scheduleReload();
        return;
      }
      const event: ChangeEvent = data;
      // Also sent when too many documents changed to name them.
      if (event.document_id === null) everything = true;
      else {
        const whole = !event.status || !isRunning(event.status);
        changed.set(event.document_id, whole || changed.get(event.document_id) === true);
      }
      scheduleReload();
    });
  };

  const workIsRunning = () => {
    const batch = client.getQueryData<BatchDetail>(keys.batch(batchId));
    return batch?.status === "PROCESSING" || countRunning(batch?.documents.by_status ?? {}) > 0;
  };
  const pollTimer = setInterval(() => {
    if (!connected && !document.hidden && workIsRunning()) reloadEverything();
  }, POLL_EVERY);

  // Browsers allow only a few connections to one server, so tabs in the background let go of theirs.
  const onVisibilityChange = () => {
    if (document.hidden) disconnect();
    else connect();
  };
  document.addEventListener("visibilitychange", onVisibilityChange);
  if (!document.hidden) connect();

  return () => {
    closed = true;
    disconnect();
    clearTimeout(reloadTimer);
    clearInterval(pollTimer);
    document.removeEventListener("visibilitychange", onVisibilityChange);
  };
}

/** Keeps the pages of the open batch up to date. */
export function useLiveUpdates(batchId: number | undefined): void {
  const client = useQueryClient();
  useEffect(() => {
    if (batchId === undefined) return;
    return connectLiveUpdates(client, batchId);
  }, [client, batchId]);
}
