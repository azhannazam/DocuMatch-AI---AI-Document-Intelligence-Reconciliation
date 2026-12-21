import { Fragment, type ReactNode } from "react";
import { ApiError, errorMessage } from "../api/client";
import { useDocument } from "../api/hooks";
import type { DocumentDetail } from "../api/types";
import { useIdParam } from "../lib/route";
import { NotFoundPage } from "../pages/not-found/NotFoundPage";
import { ErrorBanner } from "./ErrorBanner";
import { Loading } from "./Loading";

/** Loads the document in the address and handles the ways that can go wrong. */
export function DocumentGate({ children }: { children: (document: DocumentDetail) => ReactNode }) {
  const id = useIdParam();
  const { data, error, refetch } = useDocument(id);

  if (id === undefined || (error instanceof ApiError && error.status === 404)) {
    return <NotFoundPage title="Document not found" message="It may have been deleted." />;
  }
  if (data) return <Fragment key={data.id}>{children(data)}</Fragment>;
  if (error) {
    return <ErrorBanner message={errorMessage(error)} onRetry={() => void refetch()} />;
  }
  return <Loading label="Loading document…" />;
}
