import type { BatchDetail, DocStatus, Document } from "../api/types";

/** Statuses in which the server still has work to do on a document. */
export const RUNNING_STATUSES: readonly DocStatus[] = [
  "UPLOADED",
  "QUEUED",
  "OCR_RUNNING",
  "EXTRACTING",
];

export const isRunning = (status: DocStatus) => RUNNING_STATUSES.includes(status);

export function countRunning(byStatus: BatchDetail["documents"]["by_status"]): number {
  return RUNNING_STATUSES.reduce((sum, status) => sum + (byStatus[status] ?? 0), 0);
}

/** A queued job that has failed before is waiting for its next attempt. */
export function isWaitingToRetry({ status, job }: Pick<Document, "status" | "job">): boolean {
  return status === "QUEUED" && job?.status === "QUEUED" && job.last_error !== null;
}
