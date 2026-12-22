import { ExternalLink } from "lucide-react";
import { Link } from "react-router";
import { documentFileUrl, pageImageUrl } from "../../api/client";
import type { Document, ExceptionDetail, InvoiceRow } from "../../api/types";
import { opensInBrowser } from "../../components/documentColumns";
import { MatchDetails } from "../../components/MatchDetails";
import { InvoiceCard, PaymentCard, ReceiptCard } from "../../components/Records";
import { describeEvidence } from "../../lib/evidence";
import { formatAmount, formatDate } from "../../lib/format";
import { docType } from "../../lib/labels";

const sideBySide = (count: number) => (count > 1 ? "grid gap-3 md:grid-cols-2" : "grid gap-3");

/** Everything the check found, side by side where there are two of a kind. */
export function Evidence({ exception }: { exception: ExceptionDetail }) {
  const { invoices, transactions, receipts, documents, match } = exception;
  const facts = describeEvidence(exception.evidence);
  return (
    <section aria-labelledby="evidence" className="flex flex-col gap-4">
      <h2 id="evidence" className="text-lg font-semibold">
        What was found
      </h2>
      {invoices.length === 2 && <Comparison invoices={invoices as [InvoiceRow, InvoiceRow]} />}
      {invoices.length > 0 && (
        <div className={sideBySide(invoices.length)}>
          {invoices.map((invoice) => (
            <InvoiceCard key={invoice.id} invoice={invoice} />
          ))}
        </div>
      )}
      {transactions.length > 0 && (
        <div className={sideBySide(transactions.length)}>
          {transactions.map((payment) => (
            <PaymentCard key={payment.id} payment={payment} />
          ))}
        </div>
      )}
      {receipts.length > 0 && (
        <div className={sideBySide(receipts.length)}>
          {receipts.map((receipt) => (
            <ReceiptCard key={receipt.id} receipt={receipt} />
          ))}
        </div>
      )}
      {match && (
        <div className="flex flex-col gap-2 rounded-lg border border-line bg-surface p-3">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4">
            <h3 className="font-semibold">The match</h3>
            <Link
              to={`/batches/${match.batch_id}/reconciliation?match=${match.id}`}
              className="text-accent underline underline-offset-2 max-md:inline-flex max-md:min-h-11 max-md:items-center"
            >
              Open match
            </Link>
          </div>
          <MatchDetails match={match} />
        </div>
      )}
      {facts.length > 0 && (
        <div>
          <h3 className="mb-1 font-semibold">Figures the check used</h3>
          <dl className="grid max-w-xl grid-cols-[auto_minmax(0,1fr)] gap-x-6 gap-y-0.5">
            {facts.map(({ label, value }) => (
              <div key={label} className="contents">
                <dt className="text-muted">{label}</dt>
                <dd className="wrap-anywhere">{value}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}
      {documents.length > 0 && (
        <div className={sideBySide(documents.length)}>
          {documents.map((document) => (
            <DocumentPreview key={document.id} document={document} />
          ))}
        </div>
      )}
    </section>
  );
}

const fields: { label: string; value: (invoice: InvoiceRow) => string }[] = [
  { label: "Number", value: (invoice) => invoice.invoice_number ?? "–" },
  { label: "Supplier", value: (invoice) => invoice.supplier_name ?? "–" },
  {
    label: "Date",
    value: (invoice) => (invoice.invoice_date ? formatDate(invoice.invoice_date) : "–"),
  },
  {
    label: "Total",
    value: (invoice) =>
      invoice.total ? `${formatAmount(invoice.total)} ${invoice.currency ?? ""}` : "–",
  },
  { label: "File", value: (invoice) => invoice.filename },
];

/** Two invoices next to each other, saying in words which values are the same. */
function Comparison({ invoices: [left, right] }: { invoices: [InvoiceRow, InvoiceRow] }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-line bg-surface">
      <table className="w-full border-collapse text-left max-sm:text-sm">
        <caption className="sr-only">The two invoices compared</caption>
        <thead>
          <tr className="border-b border-line-strong text-sm text-muted">
            <th scope="col" className="px-3 py-2 font-medium">
              <span className="sr-only">Value</span>
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              First
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              Second
            </th>
            <th scope="col" className="px-3 py-2 font-medium max-sm:sr-only">
              Same?
            </th>
          </tr>
        </thead>
        <tbody>
          {fields.map(({ label, value }) => {
            const same = value(left) === value(right);
            return (
              <tr key={label} className="border-b border-line last:border-b-0">
                <th scope="row" className="px-3 py-1.5 font-medium max-sm:px-2">
                  {label}
                </th>
                <td className="px-3 py-1.5 wrap-anywhere max-sm:px-2">{value(left)}</td>
                <td className="px-3 py-1.5 wrap-anywhere max-sm:px-2">{value(right)}</td>
                <td
                  className={
                    same
                      ? "px-3 py-1.5 font-medium max-sm:px-2"
                      : "px-3 py-1.5 text-muted max-sm:px-2"
                  }
                >
                  {same ? "Same" : "Different"}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function DocumentPreview({ document }: { document: Document }) {
  const hasImage = (document.page_count ?? 0) > 0;
  return (
    <div className="flex min-w-0 flex-col gap-2 rounded-md border border-line bg-surface p-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3">
        <Link
          to={`/documents/${document.id}`}
          className="font-medium wrap-anywhere text-accent underline-offset-2 hover:underline max-md:inline-flex max-md:min-h-11 max-md:items-center"
        >
          {document.original_filename}
        </Link>
        <span className="text-sm text-muted">{docType[document.doc_type]}</span>
      </div>
      {hasImage && (
        <img
          src={pageImageUrl(document.id, 1)}
          alt={`First page of ${document.original_filename}`}
          loading="lazy"
          className="max-h-96 w-full rounded-sm border border-line bg-canvas object-contain object-top"
        />
      )}
      {opensInBrowser(document) && (
        <a
          href={documentFileUrl(document.id)}
          target="_blank"
          rel="noopener"
          className="inline-flex min-h-9 items-center gap-1.5 self-start text-accent underline underline-offset-2 max-md:min-h-11"
        >
          <ExternalLink aria-hidden className="size-4" />
          Original file<span className="sr-only"> of {document.original_filename}</span>
        </a>
      )}
    </div>
  );
}
