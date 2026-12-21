import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, useSyncExternalStore } from "react";
import { Link } from "react-router";
import { invalidateBatchContents, useHealth } from "../../api/hooks";
import type { BatchDetail } from "../../api/types";
import { BatchGate } from "../../components/BatchGate";
import { Button } from "../../components/Button";
import { buttonClass } from "../../components/buttonStyles";
import { LeaveGuard } from "../../components/LeaveGuard";
import { Notice } from "../../components/Notice";
import { PageHeader, PrimaryAction } from "../../components/Page";
import { usePermissions } from "../../components/userContext";
import { plural } from "../../lib/format";
import { FilePicker } from "./FilePicker";
import { FileRow } from "./FileRow";
import { UploadQueue, type UploadItem } from "./uploadQueue";

export function UploadPage() {
  return <BatchGate>{(batch) => <Upload batch={batch} />}</BatchGate>;
}

function Upload({ batch }: { batch: BatchDetail }) {
  const can = usePermissions().batch(batch);
  if (can.change) return <Uploader batch={batch} />;
  return (
    <div className="flex flex-col items-stretch gap-5">
      <PageHeader title="Upload" />
      <Notice>
        {batch.status === "CLOSED"
          ? "This batch is closed, so files cannot be added."
          : "Your role can view this batch but not add files to it."}
      </Notice>
      <Link
        to={`/batches/${batch.id}/documents`}
        className={buttonClass("secondary", "self-start")}
      >
        View documents
      </Link>
    </div>
  );
}

function Uploader({ batch }: { batch: BatchDetail }) {
  const client = useQueryClient();
  const maxMb = useHealth().data?.max_upload_mb;
  const [queue] = useState(
    () => new UploadQueue(batch.id, () => void invalidateBatchContents(client, batch.id)),
  );
  const items = useSyncExternalStore(queue.subscribe, queue.getItems);
  useEffect(() => () => queue.stop(), [queue]);

  const count = (...states: UploadItem["state"][]) =>
    items.filter((item) => states.includes(item.state)).length;
  const ready = count("ready");
  const active = count("queued", "uploading");
  const done = count("done");
  const failed = count("failed");
  const sent = active + done + failed;

  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        title="Upload"
        meta={<span className="min-w-0 wrap-anywhere text-muted">to {batch.name}</span>}
      />
      <FilePicker maxMb={maxMb} onFiles={(files) => queue.add(files, maxMb)} />

      {items.length > 0 && (
        <ul aria-label="Selected files" className="flex flex-col gap-2.5">
          {items.map((item) => (
            <FileRow
              key={item.id}
              item={item}
              onType={(docType) => queue.setDocType(item.id, docType)}
              onRemove={() => queue.remove(item.id)}
            />
          ))}
        </ul>
      )}
      <p aria-live="polite" className="text-muted">
        {sent > 0 &&
          `${done} of ${plural(sent, "file")} stored${failed > 0 ? `, ${failed} failed` : ""}.`}
      </p>

      {items.length > 0 && (
        <PrimaryAction>
          {(ready > 0 || active > 0 || sent === 0) && (
            <Button
              variant="primary"
              busy={ready === 0 && active > 0}
              disabled={ready === 0}
              onClick={() => queue.start()}
            >
              {ready > 0 ? `Upload ${plural(ready, "file")}` : active > 0 ? "Uploading…" : "Upload"}
            </Button>
          )}
          {failed > 0 && active === 0 && (
            <Button onClick={() => queue.retryFailed()}>Retry failed</Button>
          )}
          {done > 0 && active === 0 && (
            <Link
              to={`/batches/${batch.id}/documents`}
              className={buttonClass(ready > 0 ? "secondary" : "primary")}
            >
              View documents
            </Link>
          )}
        </PrimaryAction>
      )}
      <LeaveGuard active={active > 0} title="Stop the upload?" confirmLabel="Stop and leave">
        Files that are not finished will not be stored.
      </LeaveGuard>
    </div>
  );
}
