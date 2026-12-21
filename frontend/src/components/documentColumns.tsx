import { documentFileUrl } from "../api/client";
import type { Document } from "../api/types";
import { formatDateTime, formatSize } from "../lib/format";
import { docType } from "../lib/labels";
import type { Column } from "./DataTable";
import { DocStatusChip } from "./StatusChip";

/** The server shows these in the browser and sends everything else as a download. */
export function opensInBrowser(document: Document): boolean {
  return document.mime_type === "application/pdf" || document.mime_type.startsWith("image/");
}

function FileName({ document }: { document: Document }) {
  const name = document.original_filename;
  const target = opensInBrowser(document) ? { target: "_blank" } : { download: name };
  return (
    <a
      href={documentFileUrl(document.id, !opensInBrowser(document))}
      rel="noopener"
      {...target}
      className="font-medium wrap-anywhere text-accent underline-offset-2 hover:underline max-md:inline-block max-md:py-2.5"
    >
      {name}
    </a>
  );
}

export const nameColumn: Column<Document> = {
  header: "File",
  card: "title",
  cell: (document) => (
    <>
      <FileName document={document} />
      {document.error_message && (
        <p className="text-sm font-normal text-bad">{document.error_message}</p>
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
  cell: (document) => <DocStatusChip status={document.status} />,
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
      <span className="text-muted">by {document.uploaded_by.display_name}</span>
    </>
  ),
};
