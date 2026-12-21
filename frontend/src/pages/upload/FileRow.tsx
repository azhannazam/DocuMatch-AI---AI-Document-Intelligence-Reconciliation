import { X } from "lucide-react";
import { Link } from "react-router";
import type { UploadDocType } from "../../api/types";
import { iconButtonClass } from "../../components/buttonStyles";
import { cx } from "../../components/cx";
import { control } from "../../components/Field";
import { ProgressBar } from "../../components/ProgressBar";
import { StatusChip } from "../../components/StatusChip";
import { formatSize } from "../../lib/format";
import { entries, uploadDocType } from "../../lib/labels";
import type { UploadItem } from "./uploadQueue";

const wideOnPhone = "max-md:col-span-2 max-md:pr-1.5";

type FileRowProps = {
  item: UploadItem;
  onType: (docType: UploadDocType) => void;
  onRemove: () => void;
};

export function FileRow({ item, onType, onRemove }: FileRowProps) {
  const { file, state, progress, message, docType, documentId } = item;
  const editable = state === "ready" || state === "failed";
  return (
    <li className="grid grid-cols-[1fr_auto] items-center gap-x-3 gap-y-2 rounded-lg border border-line bg-surface py-2 pr-2 pl-3.5 md:grid-cols-[1fr_12rem_8rem_auto]">
      <div className="min-w-0">
        <p className="font-medium wrap-anywhere">
          {documentId === null ? (
            file.name
          ) : (
            <Link
              to={`/documents/${documentId}`}
              className="text-accent underline-offset-2 hover:underline max-md:inline-block max-md:py-2.5"
            >
              {file.name}
            </Link>
          )}
        </p>
        <p className="text-sm text-muted">{formatSize(file.size)}</p>
        {message && <p className="text-sm text-bad">{message}</p>}
      </div>
      <div className={cx("max-md:order-1 max-md:empty:hidden", state !== "done" && wideOnPhone)}>
        {editable && (
          <select
            aria-label={`Document type for ${file.name}`}
            value={docType}
            onChange={(event) => onType(event.target.value as UploadDocType)}
            className={cx(control, "border-line-strong")}
          >
            {entries(uploadDocType).map(([value, text]) => (
              <option key={value} value={value}>
                {text}
              </option>
            ))}
          </select>
        )}
        {!editable && state !== "invalid" && (
          <span className="text-muted">{uploadDocType[docType]}</span>
        )}
      </div>
      <div
        className={cx(
          "max-md:order-2 max-md:pb-1 max-md:empty:hidden",
          state === "done" ? "max-md:pr-1.5" : wideOnPhone,
        )}
      >
        {state === "queued" && <span className="text-muted">Waiting</span>}
        {state === "uploading" && (
          <div className="flex items-center gap-2">
            <ProgressBar label={`Progress of ${file.name}`} value={progress} className="flex-1" />
            <span className="shrink-0 text-sm">
              {progress < 1 ? `${Math.round(progress * 100)}%` : "Checking"}
            </span>
          </div>
        )}
        {state === "done" && <StatusChip tone="ok">Uploaded</StatusChip>}
        {state === "failed" && <StatusChip tone="bad">Failed</StatusChip>}
        {state === "invalid" && <StatusChip tone="warn">Not accepted</StatusChip>}
      </div>
      <button
        type="button"
        aria-label={`Remove ${file.name} from this list`}
        title="Remove from this list"
        disabled={state === "queued" || state === "uploading"}
        onClick={onRemove}
        className={cx(iconButtonClass, "justify-self-end disabled:invisible")}
      >
        <X aria-hidden className="size-4.5" />
      </button>
    </li>
  );
}
