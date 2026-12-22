import type { ReactNode } from "react";
import { Link } from "react-router";
import type { BatchTransaction, InvoiceRow, ReceiptRow } from "../api/types";
import { formatDate } from "../lib/format";
import { docType } from "../lib/labels";
import { AiTag } from "./AiTag";
import { ConfidenceBadge } from "./ConfidenceBadge";
import { Money } from "./Money";
import { ReconciliationChip } from "./StatusChip";

/* The two sides of a match or an exception, each as a small card with its facts. */

type CardProps = { kind: string; title: ReactNode; corner?: ReactNode; children: ReactNode };

export function RecordCard({ kind, title, corner, children }: CardProps) {
  return (
    <div className="flex min-w-0 flex-col gap-1.5 rounded-md border border-line bg-canvas px-3 py-2.5">
      <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1">
        <div className="min-w-0">
          <p className="text-sm text-muted">{kind}</p>
          <p className="font-semibold wrap-anywhere">{title}</p>
        </div>
        {corner}
      </div>
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-0.5 text-sm max-md:items-baseline">
        {children}
      </dl>
    </div>
  );
}

export function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-muted">{label}</dt>
      <dd className="text-right wrap-anywhere">{children}</dd>
    </>
  );
}

const date = (value: string | null) => (value ? formatDate(value) : "–");

export function DocumentLink({ id, children }: { id: number; children: ReactNode }) {
  return (
    <Link
      to={`/documents/${id}`}
      className="text-accent underline-offset-2 hover:underline max-md:inline-flex max-md:min-h-11 max-md:items-center"
    >
      {children}
    </Link>
  );
}

type InvoiceCardProps = { invoice: InvoiceRow; allocated?: string; kind?: string };

export function InvoiceCard({ invoice, allocated, kind = "Invoice" }: InvoiceCardProps) {
  return (
    <RecordCard
      kind={kind}
      title={`${invoice.invoice_number ?? "No number"} · ${invoice.supplier_name ?? "Unknown supplier"}`}
      corner={<ReconciliationChip status={invoice.reconciliation_status} />}
    >
      <Fact label="Total">
        <Money value={invoice.total} currency={invoice.currency} />
      </Fact>
      {allocated !== undefined && (
        <Fact label="Matched here">
          <Money value={allocated} />
        </Fact>
      )}
      {invoice.outstanding !== null && invoice.outstanding !== invoice.total && (
        <Fact label="Still owed">
          <Money value={invoice.outstanding} />
        </Fact>
      )}
      <Fact label="Invoice date">{date(invoice.invoice_date)}</Fact>
      <Fact label="Due date">{date(invoice.due_date)}</Fact>
      {invoice.confidence !== null && (
        <Fact label="Reading">
          <ConfidenceBadge value={invoice.confidence} subject="Confidence of the reading" />
        </Fact>
      )}
      <Fact label="Document">
        <DocumentLink id={invoice.document_id}>{invoice.filename}</DocumentLink>
      </Fact>
    </RecordCard>
  );
}

type PaymentCardProps = { payment: BatchTransaction; allocated?: string; kind?: string };

export function PaymentCard({ payment, allocated, kind = "Payment" }: PaymentCardProps) {
  return (
    <RecordCard kind={kind} title={payment.description}>
      <Fact label="Amount">
        <Money value={payment.amount} currency={payment.currency} />
        {payment.direction === "CREDIT" && " in"}
      </Fact>
      {allocated !== undefined && (
        <Fact label="Matched here">
          <Money value={allocated} />
        </Fact>
      )}
      <Fact label="Date">{date(payment.txn_date)}</Fact>
      {payment.reference && <Fact label="Reference">{payment.reference}</Fact>}
      {payment.counterparty_name && <Fact label="Paid to">{payment.counterparty_name}</Fact>}
      {payment.ai_hint && (
        <Fact label="AI reading">
          <span className="inline-flex items-center gap-1.5">
            <AiTag />
            <span className="sr-only">Read by AI:</span>
            <span className="min-w-0">
              {[payment.ai_hint.counterparty, ...payment.ai_hint.references]
                .filter(Boolean)
                .join(" · ")}
            </span>
          </span>
        </Fact>
      )}
      <Fact label={docType[payment.source_type]}>
        <DocumentLink id={payment.document_id}>
          {payment.filename}, line {payment.line_no}
        </DocumentLink>
      </Fact>
    </RecordCard>
  );
}

export function ReceiptCard({ receipt }: { receipt: ReceiptRow }) {
  return (
    <RecordCard
      kind="Receipt"
      title={`${receipt.receipt_number ?? "No number"} · ${receipt.payee_name ?? "Unknown payee"}`}
    >
      <Fact label="Amount">
        <Money value={receipt.amount} currency={receipt.currency} />
      </Fact>
      <Fact label="Payment date">{date(receipt.payment_date)}</Fact>
      <Fact label="Document">
        <DocumentLink id={receipt.document_id}>{receipt.filename}</DocumentLink>
      </Fact>
    </RecordCard>
  );
}
