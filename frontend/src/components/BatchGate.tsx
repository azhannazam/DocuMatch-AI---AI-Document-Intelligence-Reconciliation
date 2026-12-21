import { Fragment, type ReactNode } from "react";
import { ApiError, errorMessage } from "../api/client";
import { useBatch } from "../api/hooks";
import type { BatchDetail } from "../api/types";
import { useBatchIdParam } from "../lib/route";
import { NotFoundPage } from "../pages/not-found/NotFoundPage";
import { ErrorBanner } from "./ErrorBanner";
import { Loading } from "./Loading";

/** Loads the batch in the address and handles the ways that can go wrong. */
export function BatchGate({ children }: { children: (batch: BatchDetail) => ReactNode }) {
  const id = useBatchIdParam();
  const { data, error, refetch } = useBatch(id);

  if (id === undefined || (error instanceof ApiError && error.status === 404)) {
    return <NotFoundPage title="Batch not found" message="It may have been deleted by an admin." />;
  }
  if (data) {
    // The key gives each batch a fresh page, so nothing from the previous one lingers.
    return <Fragment key={data.id}>{children(data)}</Fragment>;
  }
  if (error) {
    return <ErrorBanner message={errorMessage(error)} onRetry={() => void refetch()} />;
  }
  return <Loading label="Loading batch…" />;
}
