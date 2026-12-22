import { Check, X } from "lucide-react";
import type { RuleCheck } from "../api/types";
import { ruleName } from "../lib/reviewLabels";
import { cx } from "./cx";

type RuleCheckListProps = { checks: RuleCheck[]; className?: string };

/**
 * The rules of a match: the gates every match must pass, then the conditions for doing it without a
 * person. Each line says "Passed" or "Failed" in words as well as with its icon and colour.
 */
export function RuleCheckList({ checks, className }: RuleCheckListProps) {
  const gates = checks.filter((check) => check.is_gate);
  const conditions = checks.filter((check) => !check.is_gate);
  return (
    <div className={cx("flex min-w-0 flex-col gap-3", className)}>
      {gates.length > 0 && <Group title="Rules every match must pass" checks={gates} gate />}
      {conditions.length > 0 && (
        <Group title="Needed to match without a person" checks={conditions} gate={false} />
      )}
    </div>
  );
}

function Group({ title, checks, gate }: { title: string; checks: RuleCheck[]; gate: boolean }) {
  return (
    <div className="min-w-0">
      <h4 className="mb-1 text-sm font-semibold text-muted">{title}</h4>
      <ul className="flex flex-col gap-1">
        {checks.map((check) => (
          <li key={check.rule} className="flex min-w-0 gap-2">
            <Mark passed={check.passed} gate={gate} />
            <span className="min-w-0 wrap-anywhere">
              <span className="font-medium">{ruleName(check.rule)}</span>
              {check.detail && <span className="text-muted"> – {check.detail}</span>}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Mark({ passed, gate }: { passed: boolean; gate: boolean }) {
  const Icon = passed ? Check : X;
  return (
    <span
      className={cx(
        "mt-0.5 inline-flex h-5 shrink-0 items-center gap-0.5 rounded-sm px-1 text-xs font-semibold",
        passed ? "bg-ok-soft text-ok" : gate ? "bg-bad-soft text-bad" : "bg-warn-soft text-warn",
      )}
    >
      <Icon aria-hidden className="size-3.5" />
      {passed ? "Passed" : "Failed"}
    </span>
  );
}

/** The failed gates, for asking a justification. */
export const failedGates = (checks: RuleCheck[]) =>
  checks.filter((check) => check.is_gate && !check.passed);
