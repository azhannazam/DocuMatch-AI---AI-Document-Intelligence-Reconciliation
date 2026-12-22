import { ArrowLeft, X } from "lucide-react";
import { useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { ApiError, errorMessage } from "../../api/client";
import { useBatchRow, useCandidates, useCreateMatch } from "../../api/review";
import type {
  BatchDetail,
  BatchTransaction,
  Candidate,
  InvoiceRow,
  ReceiptRow,
} from "../../api/types";
import { ActionBar } from "../../components/ActionBar";
import { BatchGate } from "../../components/BatchGate";
import { Button } from "../../components/Button";
import { CandidateList } from "../../components/CandidateList";
import { ErrorBanner } from "../../components/ErrorBanner";
import { TextArea } from "../../components/Field";
import { Loading } from "../../components/Loading";
import { Notice } from "../../components/Notice";
import { PageHeader } from "../../components/Page";
import { InvoiceCard, PaymentCard, ReceiptCard } from "../../components/Records";
import { useToast } from "../../components/toastContext";
import { usePermissions } from "../../components/userContext";
import { plural } from "../../lib/format";
import { BrokenRules, brokenRules } from "../reconciliation/MatchDialogs";
import { isComplete, planAllocations, shapeOf, toAllocations } from "./allocation";
import { Allocations } from "./Allocations";
import { InvoicePicker, PaymentPicker, ReceiptPicker } from "./Pickers";

export function MatchByHandPage() {
  return <BatchGate>{(batch) => <MatchByHand batch={batch} />}</BatchGate>;
}

const toPayment = (candidate: Candidate): BatchTransaction => ({
  ...candidate.transaction,
  // What the candidate says is left is the newest figure.
  allocated_minor: candidate.transaction.amount_minor - candidate.remaining_minor,
});

const idOf = (params: URLSearchParams, name: string) => Number(params.get(name)) || undefined;
const without = <T extends { id: number }>(rows: T[], id: number) =>
  rows.filter((row) => row.id !== id);

function MatchByHand({ batch }: { batch: BatchDetail }) {
  const can = usePermissions().batch(batch);
  const [params] = useSearchParams();
  const back = `/batches/${batch.id}/reconciliation`;
  const header = (
    <>
      <Link
        to={back}
        className="-mb-2 inline-flex min-h-9 items-center gap-1.5 self-start text-accent underline-offset-2 hover:underline max-md:min-h-11"
      >
        <ArrowLeft aria-hidden className="size-4" />
        Reconciliation
      </Link>
      <PageHeader title="Match by hand" />
    </>
  );
  if (!can.change) {
    return (
      <div className="flex flex-col gap-5">
        {header}
        <Notice>
          {batch.status === "CLOSED"
            ? "This batch is closed, so nothing can be matched."
            : "Only reviewers and admins can match by hand."}
        </Notice>
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-6">
      {header}
      <Builder
        batch={batch}
        invoiceId={idOf(params, "invoice")}
        transactionId={idOf(params, "transaction")}
      />
    </div>
  );
}

type BuilderProps = { batch: BatchDetail; invoiceId?: number; transactionId?: number };

function Builder({ batch, invoiceId, transactionId }: BuilderProps) {
  const navigate = useNavigate();
  const toast = useToast();
  const create = useCreateMatch(batch.id);
  const startInvoice = useBatchRow(batch.id, "invoices", invoiceId);
  const startPayment = useBatchRow(batch.id, "transactions", transactionId);
  const [invoices, setInvoices] = useState<InvoiceRow[]>([]);
  const [payments, setPayments] = useState<BatchTransaction[]>([]);
  const [receipts, setReceipts] = useState<ReceiptRow[]>([]);
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [justification, setJustification] = useState("");
  const [justificationError, setJustificationError] = useState<string>();
  const [pickInvoice, setPickInvoice] = useState(false);
  const [seeded, setSeeded] = useState({ invoice: false, payment: false });
  const justificationRef = useRef<HTMLTextAreaElement>(null);

  // The invoice or payment from the link is chosen once it is loaded.
  if (!seeded.invoice && startInvoice.data !== undefined) {
    setSeeded({ ...seeded, invoice: true });
    if (startInvoice.data) setInvoices([startInvoice.data]);
  }
  if (!seeded.payment && startPayment.data !== undefined) {
    setSeeded({ ...seeded, payment: true });
    if (startPayment.data) setPayments([startPayment.data]);
  }

  const [first] = invoices;
  const candidates = useCandidates(batch.id, first?.id);
  const freshCandidates = candidates.data ?? [];
  // Newer figures from the candidates replace the ones from when a payment was chosen.
  const chosenPayments = payments.map((payment) => {
    const fresh = freshCandidates.find((candidate) => candidate.transaction.id === payment.id);
    return fresh ? toPayment(fresh) : payment;
  });
  const plan = planAllocations(invoices, chosenPayments, typed);
  const shape = shapeOf(invoices.length, payments.length);
  const currency = first?.currency ?? payments[0]?.currency ?? batch.currency;
  const chosenIds = new Set(payments.map((payment) => payment.id));

  // A one-to-one pair whose rules are known to fail needs a justification at once.
  const pairCandidate =
    shape === "ONE_TO_ONE"
      ? freshCandidates.find((candidate) => candidate.transaction.id === payments[0]?.id)
      : undefined;
  const asked = create.error instanceof ApiError && create.error.status === 422;
  const knownBroken =
    pairCandidate && !pairCandidate.all_gates_passed
      ? brokenRules({ rule_checks: pairCandidate.checks }, null)
      : [];
  const broken = asked ? brokenRules({ rule_checks: [] }, create.error) : knownBroken;
  const needsJustification = asked || knownBroken.length > 0;

  const reset = () => {
    setTyped({});
    create.reset();
  };
  const sameCurrency = (code: string | null) =>
    !code || code === currency || (invoices.length === 0 && payments.length === 0)
      ? null
      : `In ${code}, not ${currency}. Amounts are never converted.`;
  const blockPayment = (payment: BatchTransaction) =>
    invoices.length > 1 && payments.length >= 1
      ? "Several invoices can be paid by one payment only."
      : sameCurrency(payment.currency);
  const togglePayment = (payment: BatchTransaction) => {
    reset();
    setPayments(chosenIds.has(payment.id) ? without(payments, payment.id) : [...payments, payment]);
  };

  const submit = () => {
    if (!isComplete(plan)) return;
    const text = justification.trim();
    if (needsJustification && !text) {
      setJustificationError("Explain why this match is right although a rule fails.");
      justificationRef.current?.focus();
      return;
    }
    create.mutate(
      {
        invoice_ids: invoices.map((invoice) => invoice.id),
        bank_transaction_ids: payments.map((payment) => payment.id),
        receipt_ids: receipts.map((receipt) => receipt.id),
        allocations: toAllocations(plan),
        ...(needsJustification && { justification: text }),
      },
      {
        onSuccess: (match) => {
          toast("Match created");
          void navigate(`/batches/${batch.id}/reconciliation?tab=matched&match=${match.id}`);
        },
        onError: (error) => {
          if (error instanceof ApiError && error.status === 422) {
            requestAnimationFrame(() => justificationRef.current?.focus());
          }
        },
      },
    );
  };

  if ((invoiceId && startInvoice.isPending) || (transactionId && startPayment.isPending)) {
    return <Loading label="Loading…" />;
  }

  return (
    <>
      {(startInvoice.data === null || startPayment.data === null) && (
        <Notice>The invoice or payment from the link is no longer open. Choose another one.</Notice>
      )}

      <section aria-labelledby="step-invoices" className="flex flex-col gap-3">
        <h2 id="step-invoices" className="text-lg font-semibold">
          1. {invoices.length > 1 ? "Invoices" : "Invoice"}
        </h2>
        {invoices.map((invoice) => (
          <div key={invoice.id} className="flex flex-col gap-1">
            <InvoiceCard invoice={invoice} />
            <Button
              className="self-end"
              onClick={() => {
                reset();
                setInvoices(without(invoices, invoice.id));
              }}
            >
              <X aria-hidden className="size-4" />
              Remove<span className="sr-only"> invoice {invoice.invoice_number}</span>
            </Button>
          </div>
        ))}
        {invoices.length === 0 || pickInvoice ? (
          <InvoicePicker
            batchId={batch.id}
            chosen={invoices.map((invoice) => invoice.id)}
            blocked={(invoice) =>
              payments.length > 1 && invoices.length >= 1
                ? "Several payments can pay one invoice only."
                : sameCurrency(invoice.currency)
            }
            onChoose={(invoice) => {
              reset();
              setInvoices([...invoices, invoice]);
              setPickInvoice(false);
            }}
          />
        ) : (
          payments.length <= 1 && (
            <Button className="self-start" onClick={() => setPickInvoice(true)}>
              Add another invoice
            </Button>
          )
        )}
      </section>

      <section aria-labelledby="step-payments" className="flex flex-col gap-3">
        <h2 id="step-payments" className="text-lg font-semibold">
          2. {payments.length > 1 ? "Payments" : "Payment"}
        </h2>
        {first ? (
          <>
            <p className="text-muted">
              Best fits for {first.invoice_number ?? "the invoice"} first. Choose one, or several
              that together pay it.
            </p>
            {candidates.error && (
              <ErrorBanner
                message={errorMessage(candidates.error)}
                onRetry={() => void candidates.refetch()}
              />
            )}
            {!candidates.data && !candidates.error && <Loading label="Finding payments…" />}
            {candidates.data?.length === 0 && (
              <p className="text-muted">No payment looks like it pays this invoice.</p>
            )}
            {freshCandidates.length > 0 && (
              <CandidateList
                candidates={freshCandidates}
                selected={chosenIds}
                onToggle={(candidate) => togglePayment(toPayment(candidate))}
                disabled={(candidate) => blockPayment(candidate.transaction)}
              />
            )}
          </>
        ) : (
          payments.map((payment) => <PaymentCard key={payment.id} payment={payment} />)
        )}
        <details className="rounded-md border border-line bg-surface px-3 py-1">
          <summary className="flex min-h-11 cursor-pointer items-center text-accent">
            Look for another payment
          </summary>
          <div className="pt-1 pb-3">
            <PaymentPicker
              batchId={batch.id}
              chosen={chosenIds}
              onToggle={togglePayment}
              blocked={blockPayment}
            />
          </div>
        </details>
      </section>

      <section aria-labelledby="step-receipts" className="flex flex-col gap-3">
        <h2 id="step-receipts" className="text-lg font-semibold">
          3. Receipts <span className="font-normal text-muted">(optional)</span>
        </h2>
        {receipts.map((receipt) => (
          <ReceiptCard key={receipt.id} receipt={receipt} />
        ))}
        <details className="rounded-md border border-line bg-surface px-3 py-1">
          <summary className="flex min-h-11 cursor-pointer items-center text-accent">
            Add a receipt as evidence
          </summary>
          <div className="pt-1 pb-3">
            <ReceiptPicker
              batchId={batch.id}
              chosen={new Set(receipts.map((receipt) => receipt.id))}
              onToggle={(receipt) =>
                setReceipts(
                  receipts.some((row) => row.id === receipt.id)
                    ? without(receipts, receipt.id)
                    : [...receipts, receipt],
                )
              }
            />
          </div>
        </details>
      </section>

      <section aria-labelledby="step-amounts" className="flex flex-col gap-3">
        <h2 id="step-amounts" className="text-lg font-semibold">
          4. Amounts
        </h2>
        {shape === "incomplete" && (
          <p className="text-muted">Choose at least one invoice and one payment.</p>
        )}
        {shape === "invalid" && (
          <p role="alert" className="text-bad">
            A match can join one payment with several invoices, or several payments with one
            invoice, but not several of both. Remove some.
          </p>
        )}
        {plan.rows.length > 0 && (
          <Allocations
            plan={plan}
            currency={currency}
            readOnly={create.isPending}
            onChange={(key, text) => {
              create.reset();
              setTyped({ ...typed, [key]: text });
            }}
          />
        )}
      </section>

      {needsJustification && (
        <section aria-labelledby="step-justification" className="flex flex-col gap-3">
          <h2 id="step-justification" className="text-lg font-semibold">
            5. Why is it right anyway?
          </h2>
          <p>This match does not pass every rule:</p>
          {broken.length > 0 && <BrokenRules rules={broken} />}
          <TextArea
            ref={justificationRef}
            label="Justification"
            value={justification}
            maxLength={2000}
            required
            error={justificationError}
            hint="It is kept with the match. For example “bank fee of 2.50 deducted by the sender’s bank”."
            onChange={(event) => {
              setJustification(event.target.value);
              setJustificationError(undefined);
            }}
          />
        </section>
      )}

      <ActionBar label="Create the match">
        {create.error && !asked ? <ErrorBanner message={createProblem(create.error)} /> : null}
        <div className="flex flex-wrap items-center justify-end gap-x-4 gap-y-2">
          <p className="min-w-0 flex-1 basis-56 text-sm text-muted md:text-right">
            {plural(invoices.length, "invoice")}, {plural(payments.length, "payment")}
            {receipts.length > 0 && `, ${plural(receipts.length, "receipt")}`}
          </p>
          <Button
            variant="primary"
            disabled={!isComplete(plan)}
            busy={create.isPending}
            onClick={submit}
            className="max-md:w-full"
          >
            Create match
          </Button>
        </div>
      </ActionBar>
    </>
  );
}

/** Refusals in words for people who are not accountants. */
function createProblem(error: unknown): string {
  if (error instanceof ApiError && error.code === "OVER_ALLOCATION") {
    return "Less is left on the invoice or payment than these amounts. Someone may have matched part of it in the meantime. The figures are up to date now: check the amounts and try again.";
  }
  if (error instanceof ApiError && error.status === 404) {
    return "One of the chosen items is no longer there. Someone may have changed or deleted it. Remove it and choose again.";
  }
  return errorMessage(error);
}
