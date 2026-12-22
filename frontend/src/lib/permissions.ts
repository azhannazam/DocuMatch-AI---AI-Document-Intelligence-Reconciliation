import type { Batch, User } from "../api/types";

/** Decides what to show. The server enforces the same rules. */
export function permissions(user: User) {
  const edits = user.role !== "viewer";
  const admin = user.role === "admin";
  return {
    createBatch: edits,
    manageUsers: admin,
    /** Also on a closed batch: an export changes no business data. */
    createExport: edits,
    verifyAudit: admin,
    runEvaluation: admin,
    batch: (batch: Pick<Batch, "status">) => {
      const open = batch.status !== "CLOSED";
      return {
        /** Rename, close, upload, and delete documents. */
        change: edits && open,
        reopen: admin && !open,
        delete: admin,
      };
    },
  };
}
