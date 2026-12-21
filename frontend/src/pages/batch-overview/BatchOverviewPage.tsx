import { FileUp } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router";
import { errorMessage } from "../../api/client";
import { useBatchTransition, useDeleteBatch, useDocuments } from "../../api/hooks";
import type { BatchDetail } from "../../api/types";
import { BatchGate } from "../../components/BatchGate";
import { Button } from "../../components/Button";
import { buttonClass } from "../../components/buttonStyles";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DataTable } from "../../components/DataTable";
import { nameColumn, statusColumn, typeColumn } from "../../components/documentColumns";
import { EmptyState } from "../../components/EmptyState";
import { ErrorBanner } from "../../components/ErrorBanner";
import { Loading } from "../../components/Loading";
import { Notice } from "../../components/Notice";
import { PageHeader, PrimaryAction } from "../../components/Page";
import { ProgressBar } from "../../components/ProgressBar";
import { BatchStatusChip } from "../../components/StatusChip";
import { useToast } from "../../components/toastContext";
import { usePermissions } from "../../components/userContext";
import { formatDateTime, formatPeriod, plural } from "../../lib/format";
import { docStatus, docType, entries } from "../../lib/labels";
import { countRunning } from "../../lib/processing";
import { EditBatchDialog } from "./EditBatchDialog";

export function BatchOverviewPage() {
  return <BatchGate>{(batch) => <BatchOverview batch={batch} />}</BatchGate>;
}

type OpenDialog = "edit" | "close" | "reopen" | "delete" | null;

function BatchOverview({ batch }: { batch: BatchDetail }) {
  const can = usePermissions().batch(batch);
  const [dialog, setDialog] = useState<OpenDialog>(null);
  const base = `/batches/${batch.id}`;
  const { total, by_type: byType, by_status: byStatus } = batch.documents;

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title={batch.name}
        meta={<BatchStatusChip status={batch.status} />}
        actions={
          <>
            {can.change && <Button onClick={() => setDialog("edit")}>Edit</Button>}
            {can.change && <Button onClick={() => setDialog("close")}>Close batch</Button>}
            {can.reopen && <Button onClick={() => setDialog("reopen")}>Reopen batch</Button>}
            {can.delete && <Button onClick={() => setDialog("delete")}>Delete</Button>}
            {can.change && (
              <PrimaryAction>
                <Link to={`${base}/upload`} className={buttonClass("primary")}>
                  <FileUp aria-hidden className="size-4" />
                  Upload documents
                </Link>
              </PrimaryAction>
            )}
          </>
        }
      />

      {batch.status === "CLOSED" && (
        <Notice>
          This batch is closed and read-only.{" "}
          {can.reopen ? "Reopen it to make changes." : "An admin can reopen it."}
        </Notice>
      )}

      <dl className="grid grid-cols-2 gap-x-6 gap-y-4 md:grid-cols-4">
        <Fact label="Currency">{batch.currency}</Fact>
        <Fact label="Documents">{total}</Fact>
        <Fact label="Period">{formatPeriod(batch.period_start, batch.period_end)}</Fact>
        <Fact label="Created">
          {formatDateTime(batch.created_at)}
          <span className="block text-sm font-normal text-muted">
            by {batch.created_by.display_name}
          </span>
        </Fact>
        {batch.closed_at && <Fact label="Closed">{formatDateTime(batch.closed_at)}</Fact>}
      </dl>

      {total > 0 && <Processing batch={batch} />}

      {total === 0 ? (
        <EmptyState title="No documents in this batch">
          {can.change && "Upload invoices, receipts, bank statements or transaction listings."}
        </EmptyState>
      ) : (
        <div className="grid items-start gap-6 lg:grid-cols-[1fr_16rem] lg:gap-8">
          <LatestDocuments batch={batch} />
          <div className="grid gap-6 sm:grid-cols-2 lg:grid-cols-1">
            <Counts
              title="By type"
              total={total}
              rows={entries(byType).map(([type, count]) => ({
                label: docType[type],
                count,
                to: `${base}/documents?doc_type=${type}`,
              }))}
            />
            <Counts
              title="By status"
              total={total}
              rows={entries(byStatus).map(([status, count]) => ({
                label: docStatus[status].text,
                count,
                to: `${base}/documents?status=${status}`,
              }))}
            />
          </div>
        </div>
      )}

      {dialog === "edit" && <EditBatchDialog batch={batch} onClose={() => setDialog(null)} />}
      {(dialog === "close" || dialog === "reopen") && (
        <TransitionDialog batchId={batch.id} action={dialog} onClose={() => setDialog(null)} />
      )}
      {dialog === "delete" && <DeleteBatchDialog batch={batch} onClose={() => setDialog(null)} />}
    </div>
  );
}

/** How far processing is, and what waits for a person. */
function Processing({ batch }: { batch: BatchDetail }) {
  const { total, by_status: byStatus } = batch.documents;
  const running = countRunning(byStatus);
  const review = byStatus.NEEDS_REVIEW ?? 0;
  const { data } = useDocuments(
    batch.id,
    { page: 1, page_size: 1, status: "NEEDS_REVIEW" },
    review > 0,
  );
  const first = review > 0 ? data?.items[0] : undefined;
  const waiting = [
    { status: "NEEDS_REVIEW", text: "to review", count: review },
    { status: "MAPPING_REQUIRED", text: "with unclear columns", count: byStatus.MAPPING_REQUIRED },
    { status: "FAILED", text: "failed", count: byStatus.FAILED },
  ].filter(({ count }) => count);

  if (running === 0 && waiting.length === 0) return null;
  return (
    <section
      aria-label="Progress"
      className="flex flex-col gap-3 rounded-lg border border-line bg-surface px-4 py-3.5"
    >
      {running > 0 && (
        <div className="flex flex-col gap-1.5">
          <p>
            <span className="font-semibold">Reading documents</span>: {total - running} of {total}{" "}
            done
          </p>
          <ProgressBar
            label="Documents processed"
            value={(total - running) / total}
            className="w-full"
          />
        </div>
      )}
      {waiting.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
          <p className="flex flex-wrap items-center gap-x-5 max-md:gap-y-1">
            {waiting.map(({ status, text, count }) => (
              <Link
                key={status}
                to={`/batches/${batch.id}/documents?status=${status}`}
                className="inline-flex min-h-9 items-center gap-1 text-accent underline underline-offset-2 max-md:min-h-11"
              >
                <span className="font-semibold">{count}</span> {text}
              </Link>
            ))}
          </p>
          {first && (
            <Link
              to={`/documents/${first.id}`}
              className={buttonClass("secondary", "max-sm:w-full")}
            >
              Review first document
            </Link>
          )}
        </div>
      )}
    </section>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-sm text-muted">{label}</dt>
      <dd className="font-medium wrap-anywhere">{children}</dd>
    </div>
  );
}

function LatestDocuments({ batch }: { batch: BatchDetail }) {
  const { data, error, refetch } = useDocuments(batch.id, { page: 1, page_size: 5 });
  return (
    <section aria-labelledby="latest" className="flex min-w-0 flex-col gap-3">
      <div className="flex items-baseline justify-between gap-4">
        <h2 id="latest" className="text-lg font-semibold">
          Latest documents
        </h2>
        <Link
          to={`/batches/${batch.id}/documents`}
          className="text-accent underline-offset-2 hover:underline max-md:py-2.5"
        >
          See all {batch.documents.total}
        </Link>
      </div>
      {error && <ErrorBanner message={errorMessage(error)} onRetry={() => void refetch()} />}
      {!data && !error && <Loading label="Loading documents…" />}
      {data && (
        <DataTable
          caption="Latest documents"
          columns={[nameColumn, typeColumn, statusColumn]}
          rows={data.items}
          rowKey={(document) => document.id}
        />
      )}
    </section>
  );
}

type CountsProps = {
  title: string;
  total: number;
  rows: { label: string; count: number; to: string }[];
};

function Counts({ title, rows, total }: CountsProps) {
  return (
    <section>
      <h2 className="mb-1 text-lg font-semibold">{title}</h2>
      <ul>
        {rows
          .filter((row) => row.count > 0)
          .map((row) => (
            <li key={row.to} className="border-b border-line">
              <Link
                to={row.to}
                className="flex min-h-9 items-center justify-between gap-4 underline-offset-2 hover:underline max-md:min-h-11"
              >
                {row.label} <span className="font-medium">{row.count}</span>
              </Link>
            </li>
          ))}
      </ul>
      <p className="flex justify-between py-1.5 font-semibold ledger-rule">
        Total <span>{total}</span>
      </p>
    </section>
  );
}

type TransitionDialogProps = {
  batchId: number;
  action: "close" | "reopen";
  onClose: () => void;
};

function TransitionDialog({ batchId, action, onClose }: TransitionDialogProps) {
  const transition = useBatchTransition(batchId);
  const toast = useToast();
  const closing = action === "close";
  return (
    <ConfirmDialog
      title={closing ? "Close this batch?" : "Reopen this batch?"}
      confirmLabel={closing ? "Close batch" : "Reopen batch"}
      busy={transition.isPending}
      error={transition.error}
      onClose={onClose}
      onConfirm={() =>
        transition.mutate(action, {
          onSuccess: () => {
            toast(closing ? "Batch closed" : "Batch reopened");
            onClose();
          },
        })
      }
    >
      <p>
        {closing
          ? "Its details and documents become read-only. Only an admin can reopen it."
          : "People can change its details and documents again."}
      </p>
    </ConfirmDialog>
  );
}

function DeleteBatchDialog({ batch, onClose }: { batch: BatchDetail; onClose: () => void }) {
  const remove = useDeleteBatch(batch.id);
  const navigate = useNavigate();
  const toast = useToast();
  const { total } = batch.documents;
  return (
    <ConfirmDialog
      title={`Delete “${batch.name}”?`}
      confirmLabel="Delete batch"
      danger
      busy={remove.isPending}
      error={remove.error}
      onClose={onClose}
      onConfirm={() =>
        remove.mutate(undefined, {
          onSuccess: () => {
            toast("Batch deleted");
            void navigate("/batches", { replace: true });
          },
        })
      }
    >
      <p>
        {total > 0
          ? `This also deletes ${plural(total, "document")} and the stored files.`
          : "The batch is empty."}{" "}
        It cannot be undone.
      </p>
    </ConfirmDialog>
  );
}
