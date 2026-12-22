import { Link } from "react-router";
import type { Document } from "../api/types";
import { formatDateTime, formatSize } from "../lib/format";
import { docType } from "../lib/labels";
import { isRunning, isWaitingToRetry } from "../lib/processing";
import { cx, identifierClass } from "./cx";
import type { Column } from "./DataTable";
import { ConfidenceBadge } from "./ConfidenceBadge";
import { ProgressBar } from "./ProgressBar";
import { DocStatusChip } from "./StatusChip";

/** The server shows these in the browser and sends everything else as a download. */
export function opensInBrowser(document: Document): boolean {
  return document.mime_type === "application/pdf" || document.mime_type.startsWith("image/");
}

export const nameColumn: Column<Document> = {
  header: "File",
  card: "title",
  cell: (document) => (
    <>
      <Link
        to={`/documents/${document.id}`}
        className={cx(
          "font-medium text-accent underline-offset-2 hover:underline max-md:inline-block max-md:py-2.5",
          identifierClass(document.original_filename),
        )}
      >
        {document.original_filename}
      </Link>
      {document.error_message && (
        <p className="text-sm font-normal wrap-anywhere text-bad">{document.error_message}</p>
      )}
      {isWaitingToRetry(document) && (
        <p className="text-sm font-normal wrap-anywhere text-warn">
          Will try again: {document.job?.last_error}
        </p>
      )}
    </>
  ),
};
export const typeColumn: Column<Document> = {
  header: "Type",
  cell: (document) => <span className="whitespace-nowrap">{docType[document.doc_type]}</span>,
};
export const statusColumn: Column<Document> = {
  header: "Status",
  card: "corner",
  cell: (document) => (
    <span className="inline-flex flex-col gap-1">
      <DocStatusChip status={document.status} />
      {document.job?.status === "RUNNING" && isRunning(document.status) && (
        <ProgressBar
          label={`Progress of ${document.original_filename}`}
          value={document.job.progress}
          className="w-full"
        />
      )}
    </span>
  ),
};
export const pagesColumn: Column<Document> = {
  header: "Pages",
  hideBelow: "xl",
  align: "right",
  cell: (document) => document.page_count ?? "–",
};
export const sizeColumn: Column<Document> = {
  header: "Size",
  hideBelow: "xl",
  align: "right",
  cell: (document) => (
    <span className="whitespace-nowrap">{formatSize(document.file_size_bytes)}</span>
  ),
};
export const addedColumn: Column<Document> = {
  header: "Added",
  hideBelow: "lg",
  cell: (document) => (
    <>
      <span className="whitespace-nowrap">{formatDateTime(document.uploaded_at)}</span>{" "}
      <span className={cx("text-muted", identifierClass(document.uploaded_by.display_name))}>
        by {document.uploaded_by.display_name}
      </span>
    </>
  ),
};
export const confidenceColumn: Column<Document> = {
  header: "Confidence",
  hideBelow: "lg",
  cell: (document) => <ConfidenceBadge value={document.overall_confidence} empty="–" />,
};
