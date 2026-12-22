import type {
  BatchStatus,
  DocStatus,
  ExceptionStatus,
  MatchStatus,
  ReconciliationStatus,
  Severity,
} from "../api/types";
import { batchStatus, docStatus, type Tone } from "../lib/labels";
import { exceptionStatus, matchStatus, reconciliationStatus, severity } from "../lib/reviewLabels";
import { cx } from "./cx";

const tones: Record<Tone, string> = {
  neutral: "bg-line text-ink",
  info: "bg-info-soft text-info",
  ok: "bg-ok-soft text-ok",
  warn: "bg-warn-soft text-warn",
  bad: "bg-bad-soft text-bad",
};

export function StatusChip({ tone, children }: { tone: Tone; children: string }) {
  return (
    <span
      className={cx(
        "inline-flex items-center rounded-sm px-2 py-0.5 text-sm font-medium whitespace-nowrap",
        tones[tone],
      )}
    >
      {children}
    </span>
  );
}

export function BatchStatusChip({ status }: { status: BatchStatus }) {
  const { text, tone } = batchStatus[status];
  return <StatusChip tone={tone}>{text}</StatusChip>;
}

export function DocStatusChip({ status }: { status: DocStatus }) {
  const { text, tone } = docStatus[status];
  return <StatusChip tone={tone}>{text}</StatusChip>;
}

export function ReconciliationChip({ status }: { status: ReconciliationStatus }) {
  // Rows of documents that were never matched may come without a status.
  const label = reconciliationStatus[status] as
    (typeof reconciliationStatus)[typeof status] | undefined;
  if (!label) return null;
  return <StatusChip tone={label.tone}>{label.text}</StatusChip>;
}

export function MatchStatusChip({ status }: { status: MatchStatus }) {
  const { text, tone } = matchStatus[status];
  return <StatusChip tone={tone}>{text}</StatusChip>;
}

export function ExceptionStatusChip({ status }: { status: ExceptionStatus }) {
  const { text, tone, meaning } = exceptionStatus[status];
  return (
    <span title={meaning}>
      <StatusChip tone={tone}>{text}</StatusChip>
    </span>
  );
}

/** The word carries the meaning; the colour only repeats it. */
export function SeverityChip({ value }: { value: Severity }) {
  const { text, tone } = severity[value];
  return <StatusChip tone={tone}>{`${text} priority`}</StatusChip>;
}
