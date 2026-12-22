import { ArrowLeft } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import { ApiError, errorMessage } from "../../api/client";
import { useBatch } from "../../api/hooks";
import { useException, useExceptions, type ExceptionAction } from "../../api/review";
import type { ExceptionDetail } from "../../api/types";
import { ActionBar } from "../../components/ActionBar";
import { Button } from "../../components/Button";
import { ErrorBanner } from "../../components/ErrorBanner";
import { Loading } from "../../components/Loading";
import { Notice } from "../../components/Notice";
import { PageHeader } from "../../components/Page";
import { ExceptionStatusChip, SeverityChip } from "../../components/StatusChip";
import { usePermissions } from "../../components/userContext";
import { useIsDesktop } from "../../hooks/useMediaQuery";
import { useShortcuts, useShortcutsEnabled } from "../../hooks/useShortcuts";
import { formatDateTime } from "../../lib/format";
import { useIdParam } from "../../lib/route";
import { exceptionStatus, exceptionText } from "../../lib/reviewLabels";
import { NotFoundPage } from "../not-found/NotFoundPage";
import { Evidence } from "./Evidence";
import { ExceptionDialog } from "./ExceptionDialogs";

export function ExceptionPage() {
  const id = useIdParam();
  const { data, error, refetch } = useException(id);
  if (id === undefined || (error instanceof ApiError && error.status === 404)) {
    return (
      <NotFoundPage
        title="Exception not found"
        message="It may have been removed when the data it was about changed."
      />
    );
  }
  if (error && !data) {
    return <ErrorBanner message={errorMessage(error)} onRetry={() => void refetch()} />;
  }
  if (!data) return <Loading label="Loading exception…" />;
  return <ExceptionView key={data.id} exception={data} />;
}

function ExceptionView({ exception }: { exception: ExceptionDetail }) {
  const { data: batch } = useBatch(exception.batch_id);
  const can = usePermissions();
  const canDecide = batch ? can.batch(batch).change : false;
  const [dialog, setDialog] = useState<ExceptionAction | null>(null);
  const text = exceptionText(exception.exception_type);
  const open = exception.status === "OPEN";
  // The buttons of a decision go away with it: keyboard focus moves to what replaced them, once
  // the exception is loaded again with its new status.
  const outcome = useRef<HTMLElement>(null);
  const message = useRef<HTMLParagraphElement>(null);
  const focusWhenOpen = useRef<boolean | null>(null);
  useEffect(() => {
    if (focusWhenOpen.current === open) {
      focusWhenOpen.current = null;
      (open ? message : outcome).current?.focus();
    }
  }, [open]);
  const [enabled] = useShortcutsEnabled();
  const keys = useIsDesktop() && enabled && canDecide && open;
  useShortcuts(
    useMemo(
      () => (keys ? { a: () => setDialog("approve"), r: () => setDialog("reject") } : {}),
      [keys],
    ),
  );

  return (
    <div className="flex flex-col gap-5">
      <Link
        to={`/batches/${exception.batch_id}/exceptions`}
        className="-mb-2 inline-flex min-h-9 items-center gap-1.5 self-start text-accent underline-offset-2 hover:underline max-md:min-h-11"
      >
        <ArrowLeft aria-hidden className="size-4" />
        All exceptions
      </Link>
      <PageHeader
        title={text.title}
        meta={
          <>
            <SeverityChip value={exception.severity} />
            <ExceptionStatusChip status={exception.status} />
          </>
        }
      />
      {batch?.status === "CLOSED" && <Notice>This batch is closed and read-only.</Notice>}
      <p ref={message} tabIndex={-1} className="text-lg wrap-anywhere focus:outline-none">
        {exception.message}
      </p>

      <section aria-labelledby="meaning" className="flex flex-col gap-1.5">
        <h2 id="meaning" className="text-lg font-semibold">
          Why this is shown
        </h2>
        <p className="wrap-anywhere">{exception.rule_description}</p>
        <ul className="flex list-disc flex-col gap-0.5 pl-5">
          <li>
            <strong>Approve</strong> if {text.fine}.
          </li>
          <li>
            <strong>Reject</strong> if {text.problem}.
          </li>
        </ul>
        <p className="text-sm text-muted">
          Rule {exception.rule_code} · found {formatDateTime(exception.created_at)}
        </p>
      </section>

      {!open && (
        <Outcome
          ref={outcome}
          exception={exception}
          canReopen={canDecide}
          onReopen={() => setDialog("reopen")}
        />
      )}

      <Evidence exception={exception} />

      {open && canDecide && (
        <ActionBar label="Decide">
          <div className="flex flex-wrap items-center justify-end gap-x-4 gap-y-2">
            <p className="min-w-0 flex-1 basis-60 text-sm text-muted md:text-right">
              {keys ? "Press A to approve, R to reject." : "Both need a short note."}
            </p>
            <div className="flex gap-2 max-md:w-full max-md:*:flex-1">
              <Button onClick={() => setDialog("reject")}>Reject</Button>
              <Button variant="primary" onClick={() => setDialog("approve")}>
                Approve
              </Button>
            </div>
          </div>
        </ActionBar>
      )}
      {dialog && (
        <ExceptionDialog
          exception={exception}
          action={dialog}
          onClose={() => setDialog(null)}
          onDone={() => {
            focusWhenOpen.current = dialog === "reopen";
          }}
        />
      )}
    </div>
  );
}

type OutcomeProps = {
  exception: ExceptionDetail;
  canReopen: boolean;
  onReopen: () => void;
  ref: React.Ref<HTMLElement>;
};

/** What happened to it, and the way to the next one. */
function Outcome({ exception, canReopen, onReopen, ref }: OutcomeProps) {
  const { meaning } = exceptionStatus[exception.status];
  const decided = exception.status === "APPROVED" || exception.status === "REJECTED";
  return (
    <section
      ref={ref}
      tabIndex={-1}
      aria-label="Decision"
      className="flex flex-col gap-2 rounded-md border-l-4 border-line-strong bg-surface px-3.5 py-3 focus:outline-none"
    >
      <p>
        <span className="font-semibold">{meaning}</span>
        {exception.status === "RESOLVED"
          ? ": the checks no longer find this, for example because the data was corrected."
          : exception.resolved_by && ` by ${exception.resolved_by.display_name}`}
        {decided && exception.resolved_at && `, ${formatDateTime(exception.resolved_at)}`}
      </p>
      {exception.resolution_note && (
        <p className="wrap-anywhere whitespace-pre-line text-muted">
          “{exception.resolution_note}”
        </p>
      )}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        {decided && canReopen && <Button onClick={onReopen}>Reopen</Button>}
        <NextOpen exception={exception} />
      </div>
    </section>
  );
}

function NextOpen({ exception }: { exception: ExceptionDetail }) {
  const { data } = useExceptions(exception.batch_id, { page: 1, page_size: 2, status: ["OPEN"] });
  const next = data?.items.find((row) => row.id !== exception.id);
  if (!next) return null;
  return (
    <Link
      to={`/exceptions/${next.id}`}
      className="font-medium text-accent underline underline-offset-2 max-md:inline-flex max-md:min-h-11 max-md:items-center"
    >
      Next open exception
    </Link>
  );
}
