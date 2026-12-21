import type { BatchStatus, DocStatus } from "../api/types";
import { batchStatus, docStatus, type Tone } from "../lib/labels";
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
