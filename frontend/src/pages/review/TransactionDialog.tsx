import { useRef, useState } from "react";
import { useChangeDocument } from "../../api/hooks";
import type { Corrections, Direction, DocumentDetail, Transaction } from "../../api/types";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Input, Select } from "../../components/Field";
import { FormDialog } from "../../components/FormDialog";
import { DirectedMoney } from "../../components/Money";
import { useToast } from "../../components/toastContext";
import { formatDate } from "../../lib/format";
import { direction, entries } from "../../lib/labels";
import {
  checkTransaction,
  emptyTransactionForm,
  isRowGone,
  placeTransactionErrors,
  rebaseTransaction,
  toNewTransaction,
  toTransactionForm,
  transactionChange,
  type TransactionErrors,
  type TransactionForm,
} from "./draft";

type TransactionDialogProps = {
  document: DocumentDetail;
  /** The transaction to correct, or null to add one. */
  row: Transaction | null;
  /** The same row as it is stored now, when it is on the loaded page. */
  latest?: Transaction;
  /** A new transaction goes above this one, or to the end. */
  before?: Transaction;
  /** For the labels. Null when it is not certain which one a new row will get. */
  currency: string | null;
  onSaved?: (detail: DocumentDetail) => void;
  onClose: () => void;
};

/** Corrects a transaction or adds one. */
export function TransactionDialog(props: TransactionDialogProps) {
  const { document, row, latest, before, currency, onSaved, onClose } = props;
  const change = useChangeDocument(document.id, document.batch_id);
  const toast = useToast();
  // The state the user looked at when typing. "Load the latest" moves it forward.
  const [base, setBase] = useState({ row, version: document.version });
  const [form, setForm] = useState(() => (row ? toTransactionForm(row) : emptyTransactionForm));
  const [errors, setErrors] = useState<TransactionErrors>({});
  const [problem, setProblem] = useState<string | null>(null);
  const dateRef = useRef<HTMLInputElement>(null);
  const valueDateRef = useRef<HTMLInputElement>(null);

  const outdated = !change.isPending && document.version !== base.version;
  const set = (part: Partial<TransactionForm>) => setForm((current) => ({ ...current, ...part }));
  const inCurrency = currency ? ` (${currency})` : "";

  const showErrors = (found: TransactionErrors) => {
    setErrors(found);
    if (Object.keys(found).length === 0) return;
    // The inputs are marked as invalid after the next paint.
    requestAnimationFrame(() =>
      window.document.querySelector<HTMLElement>("dialog[open] [aria-invalid=true]")?.focus(),
    );
  };

  const save = async () => {
    const found = checkTransaction(form);
    // A half-typed date looks empty from the outside.
    if (dateRef.current?.validity.badInput) found.txn_date = "Finish the date.";
    if (valueDateRef.current?.validity.badInput) found.value_date = "Finish the date or clear it.";
    showErrors(found);
    setProblem(null);
    if (Object.keys(found).length > 0) return;

    const corrected = base.row && transactionChange(base.row, form);
    const added = base.row ? null : toNewTransaction(form, before?.id);
    if (!corrected && !added) {
      onClose();
      return;
    }
    const body: Corrections = {
      version: base.version,
      ...(corrected && { transactions: [corrected] }),
      ...(added && { new_transactions: [added] }),
    };
    try {
      const detail = await change.mutateAsync({ action: "correct", body });
      toast(added ? "Transaction added" : "Corrections saved");
      onSaved?.(detail);
      onClose();
    } catch (error) {
      const placed = placeTransactionErrors(error);
      // For an outdated version, the note in the form replaces this message.
      setProblem(placed.problem);
      showErrors(placed.errors);
    }
  };

  const title = row
    ? `Correct line ${row.line_no}`
    : before
      ? `Add a row above line ${before.line_no}`
      : "Add transaction";
  return (
    <FormDialog
      title={title}
      submitLabel={row ? "Save corrections" : "Save transaction"}
      busy={change.isPending}
      error={outdated ? null : problem}
      onSubmit={() => void save()}
      onClose={onClose}
    >
      {outdated && (
        <div
          role="alert"
          className="rounded-md border-l-4 border-warn-dot bg-warn-soft px-3 py-2.5"
        >
          <p>
            Someone else changed this document. What you typed is still here, but it is not saved.
          </p>
          <Button
            className="mt-2 max-sm:whitespace-normal"
            onClick={() => {
              const newRow = latest ?? base.row;
              if (base.row && newRow) setForm(rebaseTransaction(form, base.row, newRow));
              setBase({ row: newRow, version: document.version });
              setProblem(null);
            }}
          >
            Load the latest and keep my values
          </Button>
        </div>
      )}
      {before && (
        <p className="wrap-anywhere text-muted">
          Line {before.line_no} is “{before.description}”, {formatDate(before.txn_date)}.
        </p>
      )}
      <div className="grid gap-4 sm:grid-cols-2">
        <Input
          ref={dateRef}
          label="Date"
          type="date"
          value={form.txn_date}
          error={errors.txn_date}
          onChange={(event) => set({ txn_date: event.target.value })}
        />
        <Input
          ref={valueDateRef}
          label="Value date"
          type="date"
          hint="Optional"
          value={form.value_date}
          error={errors.value_date}
          onChange={(event) => set({ value_date: event.target.value })}
        />
      </div>
      <Input
        label="Description"
        value={form.description}
        maxLength={500}
        error={errors.description}
        onChange={(event) => set({ description: event.target.value })}
      />
      <Input
        label="Reference"
        value={form.reference}
        maxLength={200}
        hint="Optional"
        error={errors.reference}
        onChange={(event) => set({ reference: event.target.value })}
      />
      <div className="grid gap-4 sm:grid-cols-2">
        <Select
          label="Type"
          value={form.direction}
          error={errors.direction}
          onChange={(event) => set({ direction: event.target.value as Direction })}
        >
          {!form.direction && <option value="">Choose</option>}
          {entries(direction).map(([key, text]) => (
            <option key={key} value={key}>
              {text} ({key === "DEBIT" ? "money out" : "money in"})
            </option>
          ))}
        </Select>
        <Input
          label={`Amount${inCurrency}`}
          inputMode="decimal"
          autoComplete="off"
          value={form.amount}
          error={errors.amount}
          onChange={(event) => set({ amount: event.target.value })}
        />
      </div>
      {/* Not a numeric keypad: the one of an iPhone has no minus sign. */}
      <Input
        label={`Balance${inCurrency}`}
        autoComplete="off"
        hint="Optional. As printed after this transaction, with a minus sign if overdrawn."
        value={form.balance}
        error={errors.balance}
        onChange={(event) => set({ balance: event.target.value })}
      />
    </FormDialog>
  );
}

type DeleteTransactionDialogProps = {
  document: DocumentDetail;
  row: Transaction;
  onDeleted: () => void;
  onClose: () => void;
};

export function DeleteTransactionDialog(props: DeleteTransactionDialogProps) {
  const { document, row, onDeleted, onClose } = props;
  const change = useChangeDocument(document.id, document.batch_id);
  const toast = useToast();
  const finish = (message: string) => {
    toast(message);
    onDeleted();
  };
  return (
    <ConfirmDialog
      title={`Delete line ${row.line_no}?`}
      confirmLabel="Delete transaction"
      danger
      busy={change.isPending}
      error={change.error}
      onClose={onClose}
      onConfirm={() =>
        change.mutate(
          {
            action: "correct",
            body: { version: document.version, deleted_transactions: [row.id] },
          },
          {
            onSuccess: () => finish("Transaction deleted"),
            onError: (error) => {
              if (isRowGone(error)) finish("This transaction had already been deleted");
            },
          },
        )
      }
    >
      <p>
        <span className="font-medium">{row.description}</span>, {formatDate(row.txn_date)},{" "}
        <DirectedMoney value={row.amount} direction={row.direction} currency={row.currency} />
      </p>
      <p>The rows below it move up. This cannot be undone.</p>
    </ConfirmDialog>
  );
}
