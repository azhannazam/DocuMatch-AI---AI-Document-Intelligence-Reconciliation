import { MapPin, TriangleAlert, Undo2 } from "lucide-react";
import type { ChangeEvent } from "react";
import { AiTag } from "../../components/AiTag";
import { ConfidenceBadge } from "../../components/ConfidenceBadge";
import { cx } from "../../components/cx";
import { control } from "../../components/Field";
import type { Field } from "../../api/types";
import { formatAmount, formatDate } from "../../lib/format";
import { fieldLabel } from "../../lib/labels";
import { checkValue, isReplaced } from "./draft";

export const fieldInputId = (name: string) => `field-${name}`;

type FieldEditorProps = {
  field: Field;
  value: string;
  dirty: boolean;
  /** Nothing was read from this file, so there is no AI value to speak of. */
  byHand: boolean;
  /** Why this field needs attention. */
  warning: string | null;
  error?: string;
  readOnly: boolean;
  selected: boolean;
  onSelect: () => void;
  onChange: (value: string) => void;
  /** Where the page image is not beside the fields, a button leads to it. */
  onShowOnPage?: () => void;
};

const wide = new Set(["supplier_address", "reference_text"]);
const smallButton =
  "inline-flex min-h-7 items-center gap-1 rounded-md px-1.5 text-sm font-medium text-accent hover:bg-sunken max-lg:min-h-11 max-lg:px-2.5 pointer-coarse:min-h-11 pointer-coarse:px-2.5";

export function FieldEditor(props: FieldEditorProps) {
  const { field, value, dirty, byHand, warning, error, readOnly, selected } = props;
  const { onSelect, onChange, onShowOnPage } = props;
  const { text, kind } = fieldLabel(field.name);
  const id = fieldInputId(field.name);
  // Also when the app itself chose another value than the model did.
  const showsAiValue = !byHand && (dirty || field.was_corrected || isReplaced(field));
  const aiText =
    kind === "date"
      ? formatDate(field.ai_value ?? "")
      : kind === "money"
        ? formatAmount(field.ai_value ?? "")
        : field.ai_value;
  const readableDate = formatDate(value);
  // A value that would be refused cannot be put back.
  const canRestore =
    !readOnly &&
    showsAiValue &&
    field.ai_value !== null &&
    value.trim() !== field.ai_value &&
    checkValue(kind, field.ai_value) === null;

  const shared = {
    id,
    maxLength: 500,
    autoComplete: "off",
    spellCheck: false,
    value,
    readOnly,
    onFocus: onSelect,
    onChange: (event: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
      onChange(event.target.value),
    "aria-invalid": error ? true : undefined,
    "aria-describedby": cx(
      `${id}-origin`,
      warning && `${id}-warning`,
      error && `${id}-error`,
      showsAiValue && `${id}-ai`,
    ),
    className: cx(
      control,
      error ? "border-bad" : warning ? "border-warn" : "border-line-strong",
      readOnly && "border-line bg-canvas",
    ),
  };

  return (
    <div
      data-selected={selected || undefined}
      className={cx(
        "flex min-w-0 flex-col gap-1 rounded-md border-l-4 py-1.5 pr-1.5 pl-2.5",
        wide.has(field.name) && "sm:col-span-2",
        warning
          ? "border-warn-dot bg-warn-soft"
          : selected
            ? "border-accent"
            : "border-transparent",
        selected && !warning && "bg-accent-soft",
      )}
    >
      {/* On a phone the badges move under a long label instead of squeezing it onto two lines. */}
      <div className="flex min-h-6 items-center justify-between gap-2 max-md:flex-wrap max-md:gap-y-0">
        <label htmlFor={id} className="font-medium">
          {text}
        </label>
        <span className="ml-auto flex shrink-0 items-center gap-1">
          <Origin field={field} dirty={dirty} byHand={byHand} />
          {onShowOnPage && (
            <button type="button" className={cx(smallButton, "-mr-1")} onClick={onShowOnPage}>
              <MapPin aria-hidden className="size-3.5" />
              Show on page<span className="sr-only">: {text}</span>
            </button>
          )}
        </span>
      </div>
      {field.name === "supplier_address" ? (
        <textarea rows={2} {...shared} className={cx(shared.className, "py-1.5")} />
      ) : (
        <input
          type={kind === "date" ? "date" : "text"}
          inputMode={kind === "money" ? "decimal" : undefined}
          autoCapitalize={kind === "currency" ? "characters" : undefined}
          {...shared}
          maxLength={kind === "currency" ? 3 : kind === "date" ? undefined : 500}
        />
      )}
      {error && (
        <p id={`${id}-error`} className="text-sm text-bad">
          {error}
        </p>
      )}
      {warning && (
        <p id={`${id}-warning`} className="flex gap-1.5 text-sm text-warn">
          <TriangleAlert aria-hidden className="mt-0.5 size-3.5 shrink-0" />
          <span className="min-w-0 wrap-anywhere">
            <span className="font-semibold">Check: </span>
            {warning}
          </span>
        </p>
      )}
      {kind === "date" && readableDate !== value && !error && (
        // Date inputs follow the browser's language, so day and month can look swapped.
        <p className="text-sm text-muted">{readableDate}</p>
      )}
      {showsAiValue && (
        <div className="flex flex-wrap items-center justify-between gap-x-2">
          <p id={`${id}-ai`} className="min-w-0 text-sm wrap-anywhere text-muted">
            {field.ai_value === null ? "The AI found no value." : `AI read: ${aiText}`}
          </p>
          {canRestore && (
            <button
              type="button"
              className={cx(smallButton, "-mr-1 ml-auto")}
              onClick={() => onChange(field.ai_value ?? "")}
            >
              <Undo2 aria-hidden className="size-3.5" />
              Use AI value <span className="sr-only">for {text}</span>
            </button>
          )}
        </div>
      )}
    </div>
  );
}

/** Where a saved value comes from, or null when it is the model's own answer. */
function originText(field: Field, byHand: boolean): string | null {
  if (field.was_corrected) return byHand ? "Entered by hand" : "Corrected";
  if (field.final_value === null) {
    return byHand || field.ai_value !== null ? "Empty" : "Not found";
  }
  return isReplaced(field) ? "From the page" : null;
}

type OriginProps = { field: Field; dirty: boolean; byHand: boolean };

function Origin({ field, dirty, byHand }: OriginProps) {
  const id = `${fieldInputId(field.name)}-origin`;
  if (dirty) {
    return (
      <span id={id} className="shrink-0 text-sm font-medium text-info">
        Not saved
      </span>
    );
  }
  const text = originText(field, byHand);
  if (text) {
    return (
      <span id={id} className="shrink-0 text-sm text-muted">
        {text}
      </span>
    );
  }
  return (
    <span id={id} className="flex shrink-0 items-center gap-1">
      <ConfidenceBadge value={field.confidence} subject="Confidence" />
      <AiTag />
      <span className="sr-only">Read by AI</span>
    </span>
  );
}
