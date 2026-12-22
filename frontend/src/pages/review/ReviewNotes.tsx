import { FileCheck2, TriangleAlert } from "lucide-react";
import { Link } from "react-router";
import { useBatchDocuments } from "../../api/hooks";
import type { DocumentDetail } from "../../api/types";
import { Button } from "../../components/Button";
import { Notice } from "../../components/Notice";
import { formatDateTime } from "../../lib/format";
import { exceptionText } from "../../lib/reviewLabels";

/** Problems with the document as a whole. */
export function Issues({ issues }: { issues: string[] }) {
  return (
    <section
      aria-labelledby="issues"
      className="rounded-md border-l-4 border-warn-dot bg-warn-soft px-3.5 py-3"
    >
      <h2 id="issues" className="flex items-center gap-2 font-semibold">
        <TriangleAlert aria-hidden className="size-4.5 shrink-0 text-warn" />
        Check this document
      </h2>
      <ul className="mt-1.5 flex list-disc flex-col gap-1 pl-5 wrap-anywhere">
        {issues.map((issue) => (
          <li key={issue}>{issue}</li>
        ))}
      </ul>
    </section>
  );
}

type VerifiedNoteProps = { document: DocumentDetail; canChange: boolean };

/** Who verified the document, and the way to the next one that needs a person. */
export function VerifiedNote({ document, canChange }: VerifiedNoteProps) {
  const { data } = useBatchDocuments(document.batch_id);
  const next = data?.find(({ id, status }) => status === "NEEDS_REVIEW" && id !== document.id);
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md border-l-4 border-ok bg-ok-soft px-3.5 py-2.5">
      <p className="flex min-w-0 items-center gap-2.5">
        <FileCheck2 aria-hidden className="size-4.5 shrink-0 text-ok" />
        <span className="wrap-anywhere">
          Checked
          {document.verified_by && ` by ${document.verified_by.display_name}`}
          {document.verified_at && `, ${formatDateTime(document.verified_at)}`}
        </span>
      </p>
      {canChange && next && (
        <Link
          to={`/documents/${next.id}`}
          className="font-medium text-accent underline underline-offset-2 max-md:py-2.5"
        >
          Next document to review
        </Link>
      )}
    </div>
  );
}

type SelectedFieldProps = {
  label: string;
  value: string;
  canChange: boolean;
  onOpen: () => void;
};

/** On a phone the field is on another tab, so its value is repeated under the page. */
export function SelectedField({ label, value, canChange, onOpen }: SelectedFieldProps) {
  return (
    <div className="flex items-center justify-between gap-3 border-t border-line px-3.5 py-2">
      <p aria-live="polite" className="min-w-0 wrap-anywhere">
        <span className="block text-sm text-muted">{label}</span>
        <span className="font-medium">{value}</span>
      </p>
      <Button onClick={onOpen}>{canChange ? "Edit field" : "View field"}</Button>
    </div>
  );
}

/** Exceptions about this document that wait for a decision. */
export function OpenExceptions({ document }: { document: DocumentDetail }) {
  const rows = document.open_exceptions;
  if (rows.length === 0) return null;
  return (
    <section
      aria-labelledby="open-exceptions"
      className="rounded-md border border-line bg-surface px-3.5 py-3"
    >
      <h2 id="open-exceptions" className="font-semibold">
        {rows.length === 1 ? "1 open exception" : `${rows.length} open exceptions`}
      </h2>
      <ul className="mt-1 flex flex-col gap-1">
        {rows.map((row) => (
          <li key={row.id} className="flex flex-wrap items-baseline gap-x-2">
            <Link
              to={`/exceptions/${row.id}`}
              className="font-medium text-accent underline-offset-2 hover:underline max-md:inline-flex max-md:min-h-11 max-md:items-center"
            >
              {exceptionText(row.exception_type).title}
            </Link>
            <span className="min-w-0 wrap-anywhere text-muted">{row.message}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Why values that matter for matching cannot be changed, and what to do instead. */
export function ApprovedMatchNote({ document }: { document: DocumentDetail }) {
  return (
    <Notice>
      This document is part of an approved match. While it is, its number, supplier, dates, amounts
      and currency cannot be changed, and it cannot be read again or deleted, so that the approved
      match stays true.{" "}
      <Link
        to={`/batches/${document.batch_id}/reconciliation?tab=matched`}
        className="text-accent underline underline-offset-2"
      >
        Unmatch it first
      </Link>{" "}
      if something is wrong.
    </Notice>
  );
}
