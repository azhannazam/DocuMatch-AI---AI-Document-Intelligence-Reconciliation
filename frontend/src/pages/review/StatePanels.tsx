import { CircleAlert, Clock, TriangleAlert } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link } from "react-router";
import { useHealth } from "../../api/hooks";
import type { DocumentDetail, DocType } from "../../api/types";
import { Button } from "../../components/Button";
import { buttonClass, type ButtonVariant } from "../../components/buttonStyles";
import { cx } from "../../components/cx";
import { Select } from "../../components/Field";
import { ProgressBar } from "../../components/ProgressBar";
import { useSecondsUntil } from "../../hooks/useSecondsUntil";
import { explainFailure } from "../../lib/failures";
import { formatWait } from "../../lib/format";
import { docStatus } from "../../lib/labels";
import { isWaitingToRetry } from "../../lib/processing";

type PanelProps = {
  tone: "info" | "warn" | "bad";
  title: string;
  children: ReactNode;
  live?: boolean;
};

const frames = {
  info: "border-info bg-surface",
  warn: "border-warn-dot bg-warn-soft",
  bad: "border-bad bg-bad-soft",
};
const icons = {
  info: <Clock aria-hidden className="mt-0.5 size-5 shrink-0 text-info" />,
  warn: <TriangleAlert aria-hidden className="mt-0.5 size-5 shrink-0 text-warn" />,
  bad: <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0 text-bad" />,
};

function Panel({ tone, title, children, live }: PanelProps) {
  return (
    <section
      role={live ? "status" : undefined}
      className={cx("flex gap-3 rounded-md border-l-4 px-4 py-3.5", frames[tone])}
    >
      {icons[tone]}
      <div className="flex min-w-0 flex-1 flex-col items-start gap-2.5 wrap-anywhere">
        <h2 className="font-semibold">{title}</h2>
        {children}
      </div>
    </section>
  );
}

type ActionProps = {
  document: DocumentDetail;
  canChange: boolean;
  busy: boolean;
  onProcessAgain: () => void;
  /** Starts entering the data, with the type that is known so far. Absent when it is not possible. */
  onByHand?: (type: DocType) => void;
};

function Actions({ children }: { children: ReactNode }) {
  return <div className="flex flex-wrap gap-2 max-sm:w-full max-sm:flex-col">{children}</div>;
}

type ByHandButtonProps = { onClick: () => void; variant?: ButtonVariant };

function ByHandButton({ onClick, variant }: ByHandButtonProps) {
  return (
    <Button variant={variant} onClick={onClick}>
      Enter the data by hand
    </Button>
  );
}

/** Queued and running documents, including those that wait for another attempt. */
export function ProcessingPanel(props: ActionProps) {
  const { document } = props;
  if (isWaitingToRetry(document)) return <RetryPanel {...props} />;

  const { status, job } = document;
  const waiting = status === "QUEUED" || status === "UPLOADED";
  const text = {
    title: waiting ? "Waiting to be read" : `${docStatus[status].text}…`,
    detail: waiting
      ? "Other documents are processed first. This page updates by itself."
      : status === "OCR_RUNNING"
        ? "The text of each page is being read."
        : "The AI model is picking out the values. This can take a minute.",
  };
  const progress = job?.progress ?? 0;
  return (
    <Panel tone="info" title={text.title}>
      <p>{text.detail}</p>
      {!waiting && (
        <div className="flex w-full max-w-md items-center gap-3">
          <ProgressBar label="Progress" value={progress} className="flex-1" />
          <span className="text-sm">{Math.round(progress * 100)}%</span>
        </div>
      )}
    </Panel>
  );
}

function RetryPanel({ document, canChange, busy, onProcessAgain, onByHand }: ActionProps) {
  const { data: health } = useHealth();
  const { job } = document;
  const seconds = useSecondsUntil(job?.run_after ?? "");
  // The job stores only text about its last error, so what is known about Ollama decides the advice.
  const ollamaDown = health?.ollama === "unavailable";
  const help = explainFailure("LLM_UNAVAILABLE", health);
  return (
    <Panel tone="warn" title={ollamaDown ? "Waiting for Ollama" : "Waiting to try again"}>
      <p>{job?.last_error}</p>
      {ollamaDown && <p>{help.advice}</p>}
      <p>
        {seconds > 0 ? `Next attempt in ${formatWait(seconds)}` : "The next attempt starts shortly"}
        {job && `. Attempts so far: ${job.attempts}.`}
      </p>
      {canChange && (
        <Actions>
          <Button variant="primary" busy={busy} onClick={onProcessAgain}>
            Process again now
          </Button>
          {onByHand && <ByHandButton onClick={() => onByHand(document.doc_type)} />}
        </Actions>
      )}
    </Panel>
  );
}

export function FailurePanel(props: ActionProps) {
  const { document, canChange, busy, onProcessAgain, onByHand } = props;
  const { data: health } = useHealth();
  const { title, advice, command, permanent } = explainFailure(document.error_code, health);
  return (
    <Panel tone="bad" title={title}>
      {document.error_message && <p>{document.error_message}</p>}
      <p>{advice}</p>
      {command && (
        <code className="max-w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 font-mono text-sm select-all">
          {command}
        </code>
      )}
      {canChange && (
        <Actions>
          <Button
            variant={permanent && onByHand ? "secondary" : "primary"}
            busy={busy}
            onClick={onProcessAgain}
          >
            Process again
          </Button>
          {onByHand && (
            <ByHandButton
              variant={permanent ? "primary" : "secondary"}
              onClick={() => onByHand(document.doc_type)}
            />
          )}
        </Actions>
      )}
    </Panel>
  );
}

type MappingPanelProps = Pick<ActionProps, "document" | "canChange" | "onByHand">;

export function MappingPanel({ document, canChange, onByHand }: MappingPanelProps) {
  return (
    <Panel tone="warn" title="Which column is which?">
      <p>
        DocuMatch could not tell for sure what the columns of this file mean, so no rows were
        imported yet.
      </p>
      <Actions>
        <Link to={`/documents/${document.id}/mapping`} className={buttonClass("primary")}>
          {canChange ? "Match columns" : "View columns"}
        </Link>
        {onByHand && <ByHandButton onClick={() => onByHand(document.doc_type)} />}
      </Actions>
    </Panel>
  );
}

type TypePanelProps = Pick<ActionProps, "canChange" | "busy" | "onByHand"> & {
  types: [DocType, string][];
  onType: (type: DocType) => void;
};

export function UnknownTypePanel(props: TypePanelProps) {
  const { types, canChange, busy, onType, onByHand } = props;
  const [type, setType] = useState<DocType | "">("");
  return (
    <Panel tone="warn" title="What kind of document is this?">
      <p>
        DocuMatch could not recognise it. Credit notes and files with several invoices end up here
        too: they are not supported.
      </p>
      {canChange ? (
        <div className="flex w-full flex-wrap items-end gap-2">
          <Select
            label="Document type"
            value={type}
            onChange={(event) => setType(event.target.value as DocType | "")}
            className="w-56 max-sm:w-full"
          >
            <option value="">Choose a type</option>
            {types.map(([key, text]) => (
              <option key={key} value={key}>
                {text}
              </option>
            ))}
          </Select>
          <Button
            variant="primary"
            busy={busy}
            disabled={!type}
            onClick={() => type && onType(type)}
          >
            Read as this type
          </Button>
          {onByHand && <ByHandButton onClick={() => onByHand(type || "UNKNOWN")} />}
        </div>
      ) : (
        <p>A reviewer can choose the type.</p>
      )}
    </Panel>
  );
}
