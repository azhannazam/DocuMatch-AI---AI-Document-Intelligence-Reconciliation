import { useState } from "react";
import { errorMessage } from "../../api/client";
import { useSaveSettings, useSettings } from "../../api/review";
import type { Settings } from "../../api/types";
import { Button } from "../../components/Button";
import { ErrorBanner } from "../../components/ErrorBanner";
import { Input } from "../../components/Field";
import { Loading } from "../../components/Loading";
import { Notice } from "../../components/Notice";
import { useToast } from "../../components/toastContext";
import { applyServerError } from "../../lib/forms";
import { suspiciousRules } from "../../lib/reviewLabels";
import { allFields, fromForm, ruleGroups, toForm, type RuleField, type RuleForm } from "./rules";

/** The rules of matching and checking. Admins only. */
export function MatchingRulesSection() {
  const { data, error, refetch } = useSettings(true);
  return (
    <section aria-labelledby="matching-rules" className="flex flex-col gap-4">
      <h2 id="matching-rules" className="text-lg font-semibold">
        Matching rules
      </h2>
      {error && <ErrorBanner message={errorMessage(error)} onRetry={() => void refetch()} />}
      {!data && !error && <Loading label="Loading settings…" />}
      {data && <RulesForm key={JSON.stringify(data)} saved={data} />}
    </section>
  );
}

function RulesForm({ saved }: { saved: Settings }) {
  const save = useSaveSettings();
  const toast = useToast();
  const [form, setForm] = useState<RuleForm>(() => toForm(saved));
  const [errors, setErrors] = useState<Partial<Record<keyof Settings, string>>>({});
  const [problem, setProblem] = useState<string | null>(null);
  // Also text that cannot be saved yet counts as a change, so that saving explains the problem.
  const dirty = JSON.stringify(form) !== JSON.stringify(toForm(saved));

  const set = (key: keyof RuleForm, value: string | boolean | string[]) => {
    setForm({ ...form, [key]: value });
    setErrors({ ...errors, [key]: undefined });
  };

  const submit = () => {
    const result = fromForm(form, saved);
    setErrors(result.errors);
    const first = Object.keys(result.errors)[0];
    if (first) {
      document.querySelector<HTMLElement>(`[data-setting="${first}"], #setting-${first}`)?.focus();
      return;
    }
    setProblem(null);
    save.mutate(result.changes, {
      onSuccess: () => toast("Settings saved. Run matching again in open batches."),
      onError: (error) =>
        setProblem(
          applyServerError(
            error,
            (name, { message }) => setErrors((current) => ({ ...current, [name]: message })),
            allFields.map((field) => field.key),
          ),
        ),
    });
  };

  return (
    <form
      noValidate
      className="flex flex-col gap-5"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <Notice>
        These rules decide when invoices and payments count as a match. Changes mark every open
        batch as out of date: run matching there again to apply them. Decisions people made are
        kept.
      </Notice>
      {ruleGroups.map((group) => (
        <fieldset key={group.title} className="flex flex-col gap-3">
          <legend className="mb-1 font-semibold">{group.title}</legend>
          <div className="grid gap-x-6 gap-y-4 md:grid-cols-2">
            {group.fields.map((field) => (
              <RuleInput
                key={field.key}
                field={field}
                value={form[field.key]}
                error={errors[field.key]}
                onChange={(value) => set(field.key, value)}
              />
            ))}
          </div>
        </fieldset>
      ))}
      <fieldset className="flex flex-col gap-1">
        <legend className="mb-1 font-semibold">Unusual payments to report</legend>
        <p className="mb-1 text-sm text-muted">
          Simple checks that point at payments worth a look. They are not a fraud detection system.
        </p>
        {suspiciousRules.map(({ code, text }) => (
          <label
            key={code}
            className="flex min-h-9 items-center gap-2.5 max-md:min-h-11 pointer-coarse:min-h-11"
          >
            <input
              type="checkbox"
              checked={form.suspicious_rules.includes(code)}
              onChange={(event) =>
                set(
                  "suspicious_rules",
                  event.target.checked
                    ? [...form.suspicious_rules, code]
                    : form.suspicious_rules.filter((rule) => rule !== code),
                )
              }
              className="size-4.5 shrink-0 accent-accent"
            />
            <span>{text}</span>
          </label>
        ))}
      </fieldset>
      {problem && <ErrorBanner message={problem} />}
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" variant="primary" busy={save.isPending} disabled={!dirty}>
          Save settings
        </Button>
        {dirty && (
          <Button onClick={() => setForm(toForm(saved))} disabled={save.isPending}>
            Undo changes
          </Button>
        )}
      </div>
    </form>
  );
}

type RuleInputProps = {
  field: RuleField;
  value: string | boolean;
  error?: string;
  onChange: (value: string | boolean) => void;
};

function RuleInput({ field, value, error, onChange }: RuleInputProps) {
  if (typeof value === "boolean") {
    const id = `setting-${field.key}`;
    return (
      <div className="flex items-start gap-2.5 md:col-span-2">
        <input
          id={id}
          type="checkbox"
          checked={value}
          aria-describedby={`${id}-help`}
          onChange={(event) => onChange(event.target.checked)}
          className="mt-0.5 size-4.5 shrink-0 accent-accent max-md:mt-3"
        />
        <div className="flex flex-col">
          <label
            htmlFor={id}
            className="font-medium max-md:flex max-md:min-h-11 max-md:items-center"
          >
            {field.label}
          </label>
          <span id={`${id}-help`} className="text-sm text-muted">
            {field.help}
          </span>
        </div>
      </div>
    );
  }
  return (
    <Input
      label={field.label}
      hint={field.help}
      error={error}
      value={value}
      inputMode={field.kind === "money" ? "decimal" : "numeric"}
      autoComplete="off"
      onChange={(event) => onChange(event.target.value)}
      data-setting={field.key}
    />
  );
}
