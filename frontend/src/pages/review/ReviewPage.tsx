import { ExternalLink, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { ApiError, documentFileUrl, errorMessage } from "../../api/client";
import { useChangeDocument, type DocumentChange } from "../../api/hooks";
import type { DocType, DocumentDetail, Field } from "../../api/types";
import { Button } from "../../components/Button";
import { buttonClass } from "../../components/buttonStyles";
import { ConfidenceBadge } from "../../components/ConfidenceBadge";
import { cx } from "../../components/cx";
import { DocumentGate } from "../../components/DocumentGate";
import { opensInBrowser } from "../../components/documentColumns";
import { ErrorBanner } from "../../components/ErrorBanner";
import { LeaveGuard } from "../../components/LeaveGuard";
import { Notice } from "../../components/Notice";
import { PageHeader } from "../../components/Page";
import { DocStatusChip } from "../../components/StatusChip";
import { Tabs } from "../../components/Tabs";
import { useToast } from "../../components/toastContext";
import { usePermissions } from "../../components/userContext";
import { useIsDesktop } from "../../hooks/useMediaQuery";
import { formatAmount, formatDate, plural, sentence } from "../../lib/format";
import { docType, fieldLabel, typesFor } from "../../lib/labels";
import { isRunning } from "../../lib/processing";
import { ConflictBanner } from "./ConflictBanner";
import { DocumentPager } from "./DocumentPager";
import {
  areLinesDirty,
  attention,
  checkDraft,
  draftValue,
  isByHand,
  isDirty,
  isFieldDirty,
  placeServerErrors,
  rebase,
  toCorrections,
  toDraftLines,
  verifyBlocker,
  type Draft,
} from "./draft";
import { FieldEditor, fieldInputId } from "./FieldEditor";
import { AiTag } from "../../components/AiTag";
import { LineItems } from "./LineItems";
import { OriginalImage, OriginalNote } from "./OriginalFile";
import { PageViewer } from "./PageViewer";
import { ReviewBar } from "./ReviewBar";
import { ChangeTypeDialog, ManualDialog, ReprocessDialog } from "./ReviewDialogs";
import {
  ApprovedMatchNote,
  Issues,
  OpenExceptions,
  SelectedField,
  VerifiedNote,
} from "./ReviewNotes";
import { FailurePanel, MappingPanel, ProcessingPanel, UnknownTypePanel } from "./StatePanels";
import { StatementSection } from "./StatementSection";
import { TechnicalPanel } from "./TechnicalPanel";

export function ReviewPage() {
  return <DocumentGate>{(document) => <Review latest={document} />}</DocumentGate>;
}

type Busy = "save" | "verify" | "other" | null;

/** Values the server refuses to change while the document is in an approved match. */
const matchingFields = new Set([
  "invoice_number",
  "supplier_name",
  "invoice_date",
  "due_date",
  "currency",
  "subtotal",
  "tax",
  "total",
  "receipt_number",
  "payee_name",
  "payment_date",
  "amount",
]);

/** After the next paint, because a field on a phone exists only while its tab is shown. */
const focusField = (name: string) =>
  requestAnimationFrame(() => {
    const input = document.getElementById(fieldInputId(name));
    // The bar at the bottom would otherwise cover fields that count as visible.
    input?.scrollIntoView({ block: "center" });
    input?.focus({ preventScroll: true });
  });

const showPageImage = () =>
  requestAnimationFrame(() =>
    document.getElementById("page-image")?.scrollIntoView({ block: "start" }),
  );

function describeValue(field: Field, value: string): string {
  const { kind } = fieldLabel(field.name);
  if (!value) return "Empty";
  return kind === "money" ? formatAmount(value) : kind === "date" ? formatDate(value) : value;
}

function Review({ latest }: { latest: DocumentDetail }) {
  const can = usePermissions().batch(latest.batch);
  const isDesktop = useIsDesktop();
  const toast = useToast();
  const change = useChangeDocument(latest.id, latest.batch_id);

  const [storedDraft, setDraft] = useState<Draft | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [problem, setProblem] = useState<string | null>(null);
  const [refused, setRefused] = useState(false);
  const [busy, setBusy] = useState<Busy>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [pageChoice, setPageChoice] = useState(1);
  const [tab, setTab] = useState<"image" | "fields">("fields");
  const [dialog, setDialog] = useState<"type" | "reprocess" | "manual" | null>(null);
  const [manualType, setManualType] = useState<DocType>("UNKNOWN");

  const dirty = isDirty(storedDraft);
  // A draft without real changes, such as an empty new row, gives way to a newer version.
  const draft = dirty || storedDraft?.base.version === latest.version ? storedDraft : null;
  // While something is typed, the page keeps showing the version it was typed on.
  const document = dirty && draft ? draft.base : latest;
  const outdated = dirty && busy === null && latest.version !== document.version;

  const { status, doc_type: type, fields } = document;
  const running = isRunning(status);
  const verified = status === "VERIFIED";
  const finished = !running && status !== "FAILED" && status !== "MAPPING_REQUIRED";
  const askType = finished && type === "UNKNOWN";
  const isStatement = type === "BANK_STATEMENT" || type === "TRANSACTION_LISTING";
  const hasImage = document.pages.length > 0;
  const byHand = isByHand(document);
  // A photo that could not be read has no page images, but the browser can show the file itself.
  const showsOriginal = byHand && !hasImage && document.mime_type.startsWith("image/");
  const hasViewer = hasImage || showsOriginal;
  const readOnly = !can.change || busy !== null;
  // Values that matter for matching are refused while the document is in an approved match.
  const locked = latest.is_in_approved_match;
  const showsBar = can.change && finished && !askType;

  const edit = (part: Partial<Pick<Draft, "fields" | "lines">>) => {
    setDraft({ ...(draft ?? { base: latest, fields: {}, lines: null }), ...part });
    setRefused(false);
  };
  const editField = (name: string, value: string) => {
    edit({ fields: { ...draft?.fields, [name]: value } });
    setErrors((current) =>
      Object.fromEntries(Object.entries(current).filter(([key]) => key !== name)),
    );
  };
  const discard = () => {
    setDraft(null);
    setErrors({});
    setProblem(null);
    setRefused(false);
  };

  const select = (name: string) => {
    setSelected(name);
    const page = fields.find((field) => field.name === name)?.page;
    if (page) setPageChoice(page);
  };

  /** Runs one change. Returns the error, so that each caller can place it. */
  const run = async (kind: Busy, request: DocumentChange): Promise<unknown> => {
    setBusy(kind);
    setProblem(null);
    try {
      await change.mutateAsync(request);
      discard();
      return null;
    } catch (error) {
      setProblem(errorMessage(error));
      return error;
    } finally {
      setBusy(null);
    }
  };

  const save = async () => {
    if (!draft || !dirty) return;
    const found = checkDraft(draft);
    // A half-typed date looks empty from the outside and must not be saved as "no date".
    for (const { name } of fields) {
      const input = window.document.getElementById(fieldInputId(name));
      if (input instanceof HTMLInputElement && input.validity.badInput) {
        found[name] = "Finish the date or clear it.";
      }
    }
    setErrors(found);
    const first = Object.keys(found)[0];
    if (first !== undefined) {
      setTab("fields");
      if (fields.some((field) => field.name === first)) focusField(first);
      else window.document.getElementById(first)?.focus();
      return;
    }
    const body = toCorrections(draft);
    const error = await run("save", { action: "correct", body });
    if (!error) {
      toast("Corrections saved");
      return;
    }
    if (!(error instanceof ApiError)) return;
    setRefused(error.status === 409);
    setErrors(placeServerErrors(draft, error.details));
  };

  const verify = async () => {
    const error = await run("verify", { action: "verify", body: { version: latest.version } });
    if (!error) toast("Marked as verified");
    const details = error instanceof ApiError ? error.details : [];
    const aboutRows = details.find(({ field }) => field === "transactions");
    if (aboutRows) setProblem(`${errorMessage(error)} ${sentence(aboutRows.issue)}`);
  };
  const processAgain = () =>
    void run("other", { action: "reprocess", body: { version: latest.version } });

  const warningOf = (field: Field) => attention(field, draft, verified, byHand);
  const attentionCount = fields.filter((field) => warningOf(field) !== null).length;
  const selectedField = fields.find((field) => field.name === selected);
  const panelProps = {
    document,
    canChange: can.change,
    busy: busy === "other",
    // Nothing would be lost, so there is nothing to confirm.
    onProcessAgain: processAgain,
    onByHand:
      can.change && fields.length === 0 && document.transaction_count === 0
        ? (known: DocType) => {
            setManualType(known);
            setDialog("manual");
          }
        : undefined,
  };
  const startEntering = ({ fields: [first] }: DocumentDetail) => {
    discard();
    setDialog(null);
    setTab("fields");
    // The button that opened the dialog is gone.
    if (first) focusField(first.name);
    else requestAnimationFrame(() => window.document.getElementById("transactions")?.focus());
  };

  const viewerClass = cx(
    "scroll-mt-17",
    isDesktop && "sticky top-17",
    isDesktop && (showsBar ? "h-[calc(100dvh-9rem)]" : "h-[calc(100dvh-5.5rem)]"),
    !isDesktop && "h-[calc(100dvh-16rem)] min-h-80",
  );
  const viewer = showsOriginal ? (
    <OriginalImage document={document} className={viewerClass} />
  ) : (
    <PageViewer
      document={document}
      pageNumber={Math.min(pageChoice, document.pages.length)}
      onPage={setPageChoice}
      selected={selected}
      needsAttention={(field) => warningOf(field) !== null}
      onSelect={(name) => {
        select(name);
        if (isDesktop) focusField(name);
      }}
      footer={
        !isDesktop &&
        selectedField && (
          <SelectedField
            label={fieldLabel(selectedField.name).text}
            value={describeValue(selectedField, draftValue(selectedField, draft))}
            canChange={can.change}
            onOpen={() => {
              setTab("fields");
              focusField(selectedField.name);
            }}
          />
        )
      }
      // A whole page is too small to read on a phone when one value on it is wanted.
      initialZoom={!isDesktop && selectedField?.bbox ? 2 : 1}
      className={viewerClass}
    />
  );

  const data = (
    <div className="flex min-w-0 flex-col gap-5">
      {document.issues.length > 0 && !running && <Issues issues={document.issues} />}
      <OpenExceptions document={latest} />
      {running && <ProcessingPanel {...panelProps} />}
      {status === "FAILED" && <FailurePanel {...panelProps} />}
      {status === "MAPPING_REQUIRED" && <MappingPanel {...panelProps} />}
      {byHand && !hasViewer && can.change && <OriginalNote document={document} />}
      {askType && (
        <UnknownTypePanel
          types={typesFor(document.mime_type)}
          canChange={can.change}
          busy={busy === "other"}
          onByHand={panelProps.onByHand}
          onType={(doc_type) =>
            void run("other", { action: "type", body: { version: latest.version, doc_type } })
          }
        />
      )}
      {fields.length > 0 && (
        <section aria-labelledby="fields" className="flex min-w-0 flex-col gap-2">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
            <h2 id="fields" className="text-lg font-semibold">
              {docType[type]}
            </h2>
            {!byHand && (
              <p className="flex items-center gap-1.5 text-sm text-muted">
                <AiTag /> marks values read by AI
              </p>
            )}
          </div>
          {attentionCount > 0 && (
            <p className="flex items-center gap-1.5 text-sm font-medium text-warn">
              <TriangleAlert aria-hidden className="size-4 shrink-0" />
              {plural(attentionCount, "field needs", "fields need")} your attention
            </p>
          )}
          <div className="grid gap-x-3 gap-y-2 sm:grid-cols-2">
            {fields.map((field) => (
              <FieldEditor
                key={field.name}
                field={field}
                value={draftValue(field, draft)}
                dirty={isFieldDirty(field, draft)}
                byHand={byHand}
                warning={warningOf(field)}
                error={errors[field.name]}
                readOnly={readOnly || (locked && matchingFields.has(field.name))}
                selected={field.name === selected}
                onSelect={() => select(field.name)}
                onChange={(value) => editField(field.name, value)}
                onShowOnPage={
                  !isDesktop && hasImage && field.bbox
                    ? () => {
                        select(field.name);
                        setTab("image");
                        showPageImage();
                      }
                    : undefined
                }
              />
            ))}
          </div>
        </section>
      )}
      {type === "INVOICE" && fields.length > 0 && (
        <LineItems
          lines={draft?.lines ?? toDraftLines(document.line_items)}
          dirty={areLinesDirty(draft)}
          readOnly={readOnly}
          empty={byHand ? "No line items yet. They are optional." : "No line items were found."}
          errors={errors}
          onChange={(lines) => edit({ lines })}
        />
      )}
      {isStatement && finished && (
        <StatementSection
          document={document}
          canChange={can.change}
          // Such as "This statement has no transactions yet."
          onChanged={() => setProblem(null)}
        />
      )}
      {!running && <TechnicalPanel document={document} />}
    </div>
  );

  const actions = (
    <>
      <a
        href={documentFileUrl(document.id, !opensInBrowser(document))}
        rel="noopener"
        {...(opensInBrowser(document)
          ? { target: "_blank" }
          : { download: document.original_filename })}
        className={buttonClass("secondary")}
      >
        <ExternalLink aria-hidden className="size-4" />
        Original file
      </a>
      {can.change && !running && !locked && (
        <Button onClick={() => setDialog("type")}>Change type</Button>
      )}
      {can.change && !running && !locked && status !== "FAILED" && (
        <Button onClick={() => setDialog("reprocess")}>Process again</Button>
      )}
    </>
  );

  return (
    <div data-wide-page className="flex flex-col gap-5">
      <DocumentPager document={document} />
      <PageHeader
        title={document.original_filename}
        meta={
          <>
            <DocStatusChip status={status} />
            <span className="text-muted">{docType[type]}</span>
            <ConfidenceBadge value={document.overall_confidence} subject="Reading confidence" />
          </>
        }
        actions={isDesktop && actions}
      />
      {latest.batch.status === "CLOSED" && <Notice>This batch is closed and read-only.</Notice>}
      {locked && can.change && <ApprovedMatchNote document={latest} />}
      {verified && <VerifiedNote document={document} canChange={can.change} />}
      {outdated && draft && (
        <ConflictBanner
          draft={draft}
          latest={latest}
          takeFocus={refused}
          onKeep={() => {
            setDraft(rebase(draft, latest));
            setProblem(null);
            setRefused(false);
          }}
          onDiscard={discard}
        />
      )}

      {hasViewer && isDesktop && (
        <div
          className={cx(
            "grid items-start gap-6",
            // A table needs more room than a form.
            isStatement ? "grid-cols-[2fr_3fr]" : "grid-cols-2",
          )}
        >
          {viewer}
          {data}
        </div>
      )}
      {hasViewer && !isDesktop && (
        <Tabs
          label="Parts of the document"
          active={tab}
          onChange={setTab}
          tabs={[
            { key: "image", label: "Image" },
            { key: "fields", label: "Fields" },
          ]}
        >
          {tab === "image" ? viewer : data}
        </Tabs>
      )}
      {!hasViewer && data}

      {/* On phones the document comes first. */}
      {!isDesktop && <div className="flex flex-wrap gap-2">{actions}</div>}

      {problem && !outdated && !showsBar && <ErrorBanner message={problem} />}
      {showsBar && (
        <ReviewBar
          problem={outdated ? null : problem}
          blocker={verifyBlocker(document, draft)}
          dirty={dirty}
          verified={verified}
          hasFields={fields.length > 0}
          busy={busy}
          onSave={() => void save()}
          onVerify={() => void verify()}
        />
      )}

      {dialog === "type" && (
        <ChangeTypeDialog
          document={latest}
          onClose={() => setDialog(null)}
          onDone={() => {
            discard();
            setDialog(null);
          }}
        />
      )}
      {dialog === "reprocess" && (
        <ReprocessDialog
          document={latest}
          onClose={() => setDialog(null)}
          onDone={() => {
            discard();
            setDialog(null);
          }}
        />
      )}
      {dialog === "manual" && (
        <ManualDialog
          document={latest}
          initialType={manualType}
          onClose={() => setDialog(null)}
          onDone={startEntering}
        />
      )}
      <LeaveGuard active={dirty} title="Leave without saving?" confirmLabel="Leave">
        Your corrections to this document are not saved and will be lost.
      </LeaveGuard>
    </div>
  );
}
