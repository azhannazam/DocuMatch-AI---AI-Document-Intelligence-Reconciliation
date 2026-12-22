import { Download, FileSpreadsheet, FileText, RotateCcw } from "lucide-react";
import { errorMessage } from "../../api/client";
import { exportDownloadUrl, useCreateExport, useExports } from "../../api/reporting";
import type { BatchDetail, Export, ExportFormat, ExportStatus } from "../../api/types";
import { BatchGate } from "../../components/BatchGate";
import { Button } from "../../components/Button";
import { buttonClass } from "../../components/buttonStyles";
import { DataTable, type Column } from "../../components/DataTable";
import { ErrorBanner } from "../../components/ErrorBanner";
import { PageHeader } from "../../components/Page";
import { QueryList } from "../../components/QueryList";
import { StatusChip } from "../../components/StatusChip";
import { useToast } from "../../components/toastContext";
import { usePermissions } from "../../components/userContext";
import { useListParams } from "../../hooks/useListParams";
import { formatDateTime, formatSize } from "../../lib/format";
import type { Tone } from "../../lib/labels";

export function ExportsPage() {
  return <BatchGate>{(batch) => <Exports batch={batch} />}</BatchGate>;
}

export const formats: Record<ExportFormat, { text: string; button: string }> = {
  XLSX: { text: "Excel", button: "Export Excel" },
  PDF: { text: "PDF", button: "Export PDF" },
};

const statuses: Record<ExportStatus, { text: string; tone: Tone }> = {
  PENDING: { text: "Being made", tone: "info" },
  READY: { text: "Ready", tone: "ok" },
  FAILED: { text: "Failed", tone: "bad" },
};

function Exports({ batch }: { batch: BatchDetail }) {
  const can = usePermissions();
  const toast = useToast();
  const { page, setPage } = useListParams();
  const query = useExports(batch.id, page);
  const create = useCreateExport(batch.id);

  const start = (format: ExportFormat) =>
    create.mutate(format, {
      onSuccess: () => {
        toast(`${formats[format].text} export started`);
        if (page > 1) setPage(1);
      },
    });

  const columns: Column<Export>[] = [
    {
      header: "Format",
      card: "title",
      cell: (row) => (
        <span className="inline-flex items-center gap-2">
          {row.format === "XLSX" ? (
            <FileSpreadsheet aria-hidden className="size-4 shrink-0 text-muted" />
          ) : (
            <FileText aria-hidden className="size-4 shrink-0 text-muted" />
          )}
          {formats[row.format].text}
        </span>
      ),
    },
    {
      header: "Status",
      card: "corner",
      cell: (row) => (
        <StatusChip tone={statuses[row.status].tone}>{statuses[row.status].text}</StatusChip>
      ),
    },
    {
      header: "Size",
      align: "right",
      cell: (row) => (row.file_size_bytes === null ? "–" : formatSize(row.file_size_bytes)),
    },
    { header: "Requested by", cell: (row) => row.created_by.display_name },
    { header: "Requested", cell: (row) => formatDateTime(row.created_at) },
    {
      header: "Finished",
      hideBelow: "lg",
      cell: (row) => (row.finished_at ? formatDateTime(row.finished_at) : "–"),
    },
  ];

  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        title="Exports"
        actions={
          can.createExport && (
            <>
              <Button
                busy={create.isPending && create.variables === "XLSX"}
                onClick={() => start("XLSX")}
              >
                <FileSpreadsheet aria-hidden className="size-4" />
                {formats.XLSX.button}
              </Button>
              <Button
                busy={create.isPending && create.variables === "PDF"}
                onClick={() => start("PDF")}
              >
                <FileText aria-hidden className="size-4" />
                {formats.PDF.button}
              </Button>
            </>
          )
        }
      />
      <p className="text-muted">
        An Excel file has the summary, matched and unmatched items, exceptions and this batch&apos;s
        audit trail. A PDF has the summary and the items that need attention. Both show the figures
        of the moment they are made.
      </p>
      {!can.createExport && (
        <p className="text-sm text-muted">
          A reviewer or admin can make new exports. You can download the ones that are ready.
        </p>
      )}
      {create.error ? <ErrorBanner message={errorMessage(create.error)} /> : null}

      <QueryList
        what="exports"
        query={query}
        page={page}
        onPage={setPage}
        filtered={false}
        empty={
          can.createExport
            ? "Choose Export Excel or Export PDF to make a report of this batch."
            : "Nobody has exported this batch yet."
        }
      >
        {(items, stale) => (
          <>
            <DataTable
              caption="Exports of this batch"
              columns={columns}
              rows={items}
              rowKey={(row) => row.id}
              stale={stale}
              actions={(row) => (
                <ExportAction
                  row={row}
                  canRetry={can.createExport}
                  busy={create.isPending}
                  onRetry={() => start(row.format)}
                />
              )}
            />
            <Failures items={items} />
          </>
        )}
      </QueryList>
    </div>
  );
}

type ExportActionProps = {
  row: Export;
  canRetry: boolean;
  busy: boolean;
  onRetry: () => void;
};

function ExportAction({ row, canRetry, busy, onRetry }: ExportActionProps) {
  if (row.status === "READY") {
    return (
      <a
        href={exportDownloadUrl(row.id)}
        download
        // Every ready export has one of these; the name says which file it is.
        aria-label={`Download ${formats[row.format].text} export of ${formatDateTime(row.created_at)}`}
        className={buttonClass("secondary")}
      >
        <Download aria-hidden className="size-4" />
        Download
      </a>
    );
  }
  if (row.status === "FAILED" && canRetry) {
    return (
      <Button disabled={busy} onClick={onRetry}>
        <RotateCcw aria-hidden className="size-4" />
        Try again
      </Button>
    );
  }
  return null;
}

/** Why exports failed, in full: the table has no room for a sentence. */
function Failures({ items }: { items: Export[] }) {
  const failed = items.filter((item) => item.status === "FAILED");
  if (failed.length === 0) return null;
  return (
    <section aria-labelledby="failed-exports" className="flex flex-col gap-2">
      <h2 id="failed-exports" className="text-lg font-semibold">
        Why exports failed
      </h2>
      <ul className="flex flex-col gap-2">
        {failed.map((item) => (
          <li
            key={item.id}
            className="rounded-md border-l-4 border-bad bg-bad-soft px-3 py-2.5 wrap-anywhere"
          >
            <span className="font-medium">
              {formats[item.format].text} export of {formatDateTime(item.created_at)}:
            </span>{" "}
            {item.error_message ?? "No reason was given."}
          </li>
        ))}
      </ul>
    </section>
  );
}
