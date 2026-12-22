import { Download, ExternalLink, FileUp, Trash2 } from "lucide-react";
import { useCallback, useState } from "react";
import { Link } from "react-router";
import { documentFileUrl, errorMessage } from "../../api/client";
import { PAGE_SIZE, useDeleteDocument, useDocuments } from "../../api/hooks";
import type { BatchDetail, Document } from "../../api/types";
import { BatchGate } from "../../components/BatchGate";
import { Button } from "../../components/Button";
import { buttonClass } from "../../components/buttonStyles";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DataTable } from "../../components/DataTable";
import {
  addedColumn,
  confidenceColumn,
  nameColumn,
  opensInBrowser,
  pagesColumn,
  sizeColumn,
  statusColumn,
  typeColumn,
} from "../../components/documentColumns";
import { EmptyState } from "../../components/EmptyState";
import { ErrorBanner } from "../../components/ErrorBanner";
import { Select } from "../../components/Field";
import { FilterBar, SearchField } from "../../components/FilterBar";
import { Loading } from "../../components/Loading";
import { Notice } from "../../components/Notice";
import { PageHeader, PrimaryAction } from "../../components/Page";
import { Pagination } from "../../components/Pagination";
import { RowAction } from "../../components/RowAction";
import { useToast } from "../../components/toastContext";
import { usePermissions } from "../../components/userContext";
import { useListParams } from "../../hooks/useListParams";
import { docStatus, docType, entries } from "../../lib/labels";

const columns = [
  nameColumn,
  typeColumn,
  statusColumn,
  confidenceColumn,
  pagesColumn,
  sizeColumn,
  addedColumn,
];

export function DocumentsPage() {
  return <BatchGate>{(batch) => <Documents batch={batch} />}</BatchGate>;
}

function Documents({ batch }: { batch: BatchDetail }) {
  const can = usePermissions().batch(batch);
  const [deleting, setDeleting] = useState<Document | null>(null);
  const { params, page, setFilter, setPage, clear } = useListParams();
  const search = useCallback((value: string) => setFilter("q", value), [setFilter]);

  const q = params.get("q") ?? "";
  const type = entries(docType).find(([key]) => key === params.get("doc_type"))?.[0];
  const status = entries(docStatus).find(([key]) => key === params.get("status"))?.[0];
  const filtered = Boolean(q || type || status);
  const { data, error, refetch, isPlaceholderData } = useDocuments(batch.id, {
    page,
    doc_type: type,
    status,
    q,
  });

  // Offer only what this batch contains, plus the current choice.
  const { total, by_type: byType, by_status: byStatus } = batch.documents;
  const typeOptions = entries(docType).filter(([key]) => byType[key] || key === type);
  const statusOptions = entries(docStatus).filter(([key]) => byStatus[key] || key === status);

  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        title="Documents"
        actions={
          can.change && (
            <PrimaryAction>
              <Link to={`/batches/${batch.id}/upload`} className={buttonClass("primary")}>
                <FileUp aria-hidden className="size-4" />
                Upload documents
              </Link>
            </PrimaryAction>
          )
        }
      />
      {batch.status === "CLOSED" && <Notice>This batch is closed and read-only.</Notice>}

      {(total > 0 || filtered) && (
        <FilterBar>
          <SearchField label="Search by file name" value={q} onSearch={search} />
          <Select
            label="Type"
            value={type ?? ""}
            onChange={(event) => setFilter("doc_type", event.target.value)}
            className="md:w-52"
          >
            <option value="">All</option>
            {typeOptions.map(([key, text]) => (
              <option key={key} value={key}>
                {text} ({byType[key] ?? 0})
              </option>
            ))}
          </Select>
          <Select
            label="Status"
            value={status ?? ""}
            onChange={(event) => setFilter("status", event.target.value)}
            className="md:w-44"
          >
            <option value="">All</option>
            {statusOptions.map(([key, { text }]) => (
              <option key={key} value={key}>
                {text} ({byStatus[key] ?? 0})
              </option>
            ))}
          </Select>
          {filtered && <Button onClick={clear}>Clear filters</Button>}
        </FilterBar>
      )}

      {error && <ErrorBanner message={errorMessage(error)} onRetry={() => void refetch()} />}
      {!data && !error && <Loading label="Loading documents…" />}
      {data && data.items.length > 0 && (
        <DataTable
          caption="Documents"
          columns={columns}
          rows={data.items}
          rowKey={(document) => document.id}
          stale={isPlaceholderData}
          actions={(document) => (
            <>
              {opensInBrowser(document) && (
                <RowAction
                  icon={ExternalLink}
                  label="Open"
                  subject={document.original_filename}
                  href={documentFileUrl(document.id)}
                  target="_blank"
                />
              )}
              <RowAction
                icon={Download}
                label="Download"
                subject={document.original_filename}
                href={documentFileUrl(document.id, true)}
                download={document.original_filename}
              />
              {can.change && (
                <RowAction
                  icon={Trash2}
                  label="Delete"
                  subject={document.original_filename}
                  onClick={() => setDeleting(document)}
                />
              )}
            </>
          )}
        />
      )}
      {data?.items.length === 0 &&
        (filtered || page > 1 ? (
          <EmptyState title="Nothing matches">
            Change the search or the filters to see other files.
          </EmptyState>
        ) : (
          <EmptyState title="No files yet">
            {can.change && "Upload invoices, receipts, bank statements or transaction listings."}
          </EmptyState>
        ))}
      {data && <Pagination page={page} pageSize={PAGE_SIZE} total={data.total} onPage={setPage} />}

      {deleting && (
        <DeleteDocumentDialog
          batchId={batch.id}
          document={deleting}
          onClose={() => setDeleting(null)}
          onDeleted={() => {
            // Deleting the last page's only row would leave that page empty.
            if (data?.items.length === 1 && page > 1) setPage(page - 1);
            setDeleting(null);
          }}
        />
      )}
    </div>
  );
}

type DeleteDocumentDialogProps = {
  batchId: number;
  document: Document;
  onClose: () => void;
  onDeleted: () => void;
};

function DeleteDocumentDialog(props: DeleteDocumentDialogProps) {
  const { batchId, document, onClose, onDeleted } = props;
  const remove = useDeleteDocument(batchId);
  const toast = useToast();
  return (
    <ConfirmDialog
      title="Delete this file?"
      confirmLabel="Delete"
      danger
      busy={remove.isPending}
      error={remove.error}
      onClose={onClose}
      onConfirm={() =>
        remove.mutate(document.id, {
          onSuccess: () => {
            toast("File deleted");
            onDeleted();
          },
        })
      }
    >
      <p>
        <strong className="wrap-anywhere">{document.original_filename}</strong> will be removed from
        this batch and from storage. This cannot be undone.
      </p>
    </ConfirmDialog>
  );
}
