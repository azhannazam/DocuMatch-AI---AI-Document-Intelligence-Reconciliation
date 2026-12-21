import { ArrowLeft, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { ApiError, errorMessage } from "../../api/client";
import { useChangeDocument, useMapping } from "../../api/hooks";
import type { DocumentDetail, Mapping } from "../../api/types";
import { Button } from "../../components/Button";
import { buttonClass } from "../../components/buttonStyles";
import { cx } from "../../components/cx";
import { DocumentGate } from "../../components/DocumentGate";
import { ErrorBanner } from "../../components/ErrorBanner";
import { Input, Select } from "../../components/Field";
import { Loading } from "../../components/Loading";
import { Notice } from "../../components/Notice";
import { PageHeader, PrimaryAction } from "../../components/Page";
import { useToast } from "../../components/toastContext";
import { usePermissions } from "../../components/userContext";
import { formatDate, plural, sentence } from "../../lib/format";
import { entries } from "../../lib/labels";
import { isRunning } from "../../lib/processing";
import {
  amountStyles,
  checkMapping,
  dateExample,
  dateFormats,
  targetsFor,
  toForm,
  toInput,
  type AmountStyle,
  type MappingForm,
} from "./mapping";

export function MappingPage() {
  return <DocumentGate>{(document) => <MatchColumns document={document} />}</DocumentGate>;
}

function MatchColumns({ document }: { document: DocumentDetail }) {
  const [sheet, setSheet] = useState<string>();
  const { data, error, refetch } = useMapping(document.id, sheet);
  const otherKind = error instanceof ApiError && error.status === 409;

  return (
    <div className="flex flex-col gap-5">
      <Link
        to={`/documents/${document.id}`}
        className="-mb-2 -ml-1.5 inline-flex min-h-9 max-w-full items-center gap-1.5 self-start rounded-md px-1.5 text-accent underline-offset-2 hover:underline max-md:min-h-11 pointer-coarse:min-h-11"
      >
        <ArrowLeft aria-hidden className="size-4 shrink-0" />
        <span className="truncate">{document.original_filename}</span>
      </Link>
      <PageHeader title="Match columns" />
      {otherKind && <Notice>{errorMessage(error)}</Notice>}
      {error && !otherKind && (
        <ErrorBanner message={errorMessage(error)} onRetry={() => void refetch()} />
      )}
      {!data && !error && <Loading label="Reading the file…" />}
      {data && (
        <MappingEditor
          // Another sheet has other columns, so the choices start again.
          key={data.sheet}
          document={document}
          mapping={data}
          onSheet={setSheet}
        />
      )}
    </div>
  );
}

type MappingEditorProps = {
  document: DocumentDetail;
  mapping: Mapping;
  onSheet: (sheet: string) => void;
};

function MappingEditor({ document, mapping, onSheet }: MappingEditorProps) {
  const can = usePermissions().batch(document.batch);
  const change = useChangeDocument(document.id, document.batch_id);
  const navigate = useNavigate();
  const toast = useToast();
  const [form, setForm] = useState(() => toForm(mapping));
  const [errors, setErrors] = useState<Record<string, string>>({});
  // The version these choices are based on. After a conflict the user has been told, so it moves on.
  const [version, setVersion] = useState<number | null>(document.version);

  const editable = can.change && !isRunning(document.status);
  const set = (part: Partial<MappingForm>) => setForm({ ...form, ...part });
  const targets = targetsFor(form.amount_style);
  const example = dateExample(mapping, form.columns.txn_date, form.date_format);

  const submit = async () => {
    const found = checkMapping(form);
    setErrors(found);
    if (Object.keys(found).length > 0) {
      requestAnimationFrame(() =>
        window.document.querySelector<HTMLElement>("main [aria-invalid=true]")?.focus(),
      );
      return;
    }
    try {
      const detail = await change.mutateAsync({
        action: "mapping",
        body: toInput(form, mapping.sheet, version ?? document.version),
      });
      toast(
        detail.import_report
          ? `${plural(detail.import_report.imported, "row")} imported`
          : "Columns saved",
      );
      void navigate(`/documents/${document.id}`);
    } catch (error) {
      if (!(error instanceof ApiError)) return;
      if (error.status === 409) setVersion(null);
      const placed = error.details.map(({ field, issue }) => [
        field === "save_as_profile" ? "profile" : field.replace("columns.", ""),
        sentence(issue),
      ]);
      setErrors(Object.fromEntries(placed) as Record<string, string>);
    }
  };

  return (
    <form
      noValidate
      className="flex min-w-0 flex-col gap-6"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      {document.batch.status === "CLOSED" && <Notice>This batch is closed and read-only.</Notice>}
      {document.batch.status !== "CLOSED" && !can.change && (
        <Notice>Your role can view this file but not import it.</Notice>
      )}
      {mapping.unclear.length > 0 && (
        <section
          aria-labelledby="unclear"
          className="rounded-md border-l-4 border-warn-dot bg-warn-soft px-3.5 py-3"
        >
          <h2 id="unclear" className="flex items-center gap-2 font-semibold">
            <TriangleAlert aria-hidden className="size-4.5 shrink-0 text-warn" />
            What is not clear yet
          </h2>
          <ul className="mt-1.5 flex list-disc flex-col gap-1 pl-5 wrap-anywhere">
            {mapping.unclear.map((text) => (
              <li key={text}>{text}</li>
            ))}
          </ul>
        </section>
      )}
      {mapping.profile_name && (
        <Notice>Filled in from the saved profile “{mapping.profile_name}”.</Notice>
      )}
      {document.transaction_count > 0 && editable && (
        <Notice>
          {plural(document.transaction_count, "transaction")} from this file will be replaced, with
          any corrections made to them.
        </Notice>
      )}

      <Preview mapping={mapping} form={form} />

      <fieldset disabled={!editable} className="flex min-w-0 flex-col gap-6">
        <section aria-labelledby="layout" className="flex flex-col gap-3">
          <h2 id="layout" className="text-lg font-semibold">
            How the file is written
          </h2>
          <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
            {mapping.sheets.length > 1 && (
              <Select
                label="Sheet"
                value={mapping.sheet}
                onChange={(event) => onSheet(event.target.value)}
              >
                {mapping.sheets.map((name) => (
                  <option key={name}>{name}</option>
                ))}
              </Select>
            )}
            <Select
              label="Date format"
              value={form.date_format}
              error={errors.date_format}
              hint={
                example &&
                `“${example.text}” in the first row is read as ${formatDate(example.date)}.`
              }
              onChange={(event) => set({ date_format: event.target.value })}
            >
              <option value="">Choose a format</option>
              {entries(dateFormats).map(([key, text]) => (
                <option key={key} value={key}>
                  {text}
                </option>
              ))}
            </Select>
            <Select
              label="Amount style"
              value={form.amount_style}
              error={errors.amount_style}
              onChange={(event) => set({ amount_style: event.target.value as AmountStyle | "" })}
            >
              <option value="">Choose a style</option>
              {entries(amountStyles).map(([key, text]) => (
                <option key={key} value={key}>
                  {text}
                </option>
              ))}
            </Select>
            {form.amount_style === "SIGNED" && (
              <Select
                label="A minus sign means"
                value={form.negative_is_debit ? "debit" : "credit"}
                onChange={(event) => set({ negative_is_debit: event.target.value === "debit" })}
              >
                <option value="debit">Money out (debit)</option>
                <option value="credit">Money in (credit)</option>
              </Select>
            )}
          </div>
        </section>

        <section aria-labelledby="columns" className="flex flex-col gap-3">
          <h2 id="columns" className="text-lg font-semibold">
            Which column holds what
          </h2>
          {!form.amount_style && (
            <p className="text-muted">Choose an amount style to see the columns for amounts.</p>
          )}
          <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
            {targets.map(({ key, label, required }) => (
              <Select
                key={key}
                label={label}
                value={form.columns[key] ?? ""}
                error={errors[key]}
                hint={required ? undefined : "Optional"}
                onChange={(event) =>
                  set({ columns: { ...form.columns, [key]: event.target.value } })
                }
              >
                <option value="">{required ? "Choose a column" : "Not in this file"}</option>
                {mapping.headers.map((header, index) => (
                  <option key={`${header}-${index}`} value={header}>
                    {header || `Column ${index + 1}`}
                  </option>
                ))}
              </Select>
            ))}
          </div>
        </section>

        {editable && (
          <section aria-labelledby="profile" className="flex flex-col gap-2">
            <h2 id="profile" className="text-lg font-semibold">
              Next time
            </h2>
            <label className="flex min-h-9 items-center gap-2.5 max-md:min-h-11 pointer-coarse:min-h-11">
              <input
                type="checkbox"
                checked={form.saveProfile}
                onChange={(event) => set({ saveProfile: event.target.checked })}
                className="size-4.5 shrink-0 accent-accent"
              />
              <span>
                Save as profile, so files with the same columns are imported without asking
              </span>
            </label>
            {form.saveProfile && (
              <Input
                label="Profile name"
                value={form.profile}
                maxLength={100}
                autoComplete="off"
                error={errors.profile}
                hint="For example the name of the bank."
                onChange={(event) => set({ profile: event.target.value })}
                className="max-w-sm"
              />
            )}
          </section>
        )}
      </fieldset>

      {change.error && (
        <ErrorBanner
          message={
            version === null
              ? `${errorMessage(change.error)} Your choices are still here. Check them and import again.`
              : errorMessage(change.error)
          }
        />
      )}
      {editable ? (
        <PrimaryAction>
          <Button type="submit" variant="primary" busy={change.isPending}>
            Import rows
          </Button>
        </PrimaryAction>
      ) : (
        <Link to={`/documents/${document.id}`} className={buttonClass("secondary", "self-start")}>
          Back to the document
        </Link>
      )}
    </form>
  );
}

/** The first rows as they are in the file, with the chosen meaning above each column. */
function Preview({ mapping, form }: { mapping: Mapping; form: MappingForm }) {
  const targets = targetsFor(form.amount_style);
  const meaning = (header: string) =>
    targets.find(({ key }) => header && form.columns[key] === header)?.label;
  return (
    <section aria-labelledby="preview" className="flex min-w-0 flex-col gap-2">
      <h2 id="preview" className="text-lg font-semibold">
        First rows of the file
      </h2>
      <div
        role="group"
        aria-labelledby="preview"
        // Wide files scroll inside this frame, which needs focus for the arrow keys.
        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
        tabIndex={0}
        className="max-h-96 overflow-auto rounded-lg border border-line bg-surface"
      >
        <table className="w-full border-collapse text-left text-sm">
          <caption className="sr-only">
            First rows of the sheet {mapping.sheet}, with the chosen meaning of each column
          </caption>
          <thead className="sticky top-0 bg-surface">
            <tr className="border-b border-line-strong align-bottom">
              <th scope="col" className="px-3 py-2 font-medium text-muted">
                Row
              </th>
              {mapping.headers.map((header, index) => {
                const label = meaning(header);
                return (
                  <th
                    key={`${header}-${index}`}
                    scope="col"
                    className={cx(
                      "border-l border-line px-3 py-2 font-medium whitespace-nowrap",
                      label && "bg-accent-soft",
                    )}
                  >
                    <span className={cx("block", label ? "text-accent" : "font-normal text-muted")}>
                      {label ?? "Not used"}
                    </span>
                    {header || `Column ${index + 1}`}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {mapping.preview.map(({ row, cells }) => (
              <tr key={row} className="border-b border-line last:border-b-0">
                <td className="px-3 py-1.5 text-muted">{row}</td>
                {mapping.headers.map((header, index) => (
                  <td
                    key={`${header}-${index}`}
                    className="max-w-72 truncate border-l border-line px-3 py-1.5"
                    title={cells[index]}
                  >
                    {cells[index]}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {mapping.preview.length === 0 && <p className="text-muted">This sheet has no rows.</p>}
    </section>
  );
}
