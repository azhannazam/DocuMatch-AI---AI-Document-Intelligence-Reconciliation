import { TriangleAlert } from "lucide-react";
import { cx } from "./cx";

export type ConfidenceLevel = "low" | "fair" | "high";

/** Percent, rounded down so that 0.799 never reads as 80 % while it counts as below 0.8. */
export const confidencePercent = (value: number): number =>
  Math.max(0, Math.min(100, Math.floor(value * 100 + 1e-9)));

export function confidenceLevel(value: number): ConfidenceLevel {
  if (value < 0.6) return "low";
  return value < 0.8 ? "fair" : "high";
}

const styles: Record<ConfidenceLevel, string> = {
  low: "bg-bad-soft text-bad",
  fair: "bg-warn-soft text-warn",
  high: "bg-ok-soft text-ok",
};

type ConfidenceBadgeProps = {
  value: number | null;
  /** What it is about, for screen readers: "Confidence of Total". */
  subject?: string;
  /** Shown instead of nothing when there is no value, such as "–" in a table cell. */
  empty?: string;
};

/**
 * How sure the reading is: red below 0.6, amber up to 0.8, green from there. Always with the number,
 * never by colour alone. A document read before confidence was measured shows nothing.
 */
export function ConfidenceBadge({ value, subject = "Confidence", empty }: ConfidenceBadgeProps) {
  if (value === null) {
    if (empty === undefined) return null;
    return (
      <span className="text-muted" title="Not measured">
        <span aria-hidden>{empty}</span>
        <span className="sr-only">{subject}: not measured</span>
      </span>
    );
  }
  const level = confidenceLevel(value);
  const percent = confidencePercent(value);
  return (
    <span
      title={`${subject}: ${percent}% (${level})`}
      className={cx(
        "inline-flex items-center gap-1 rounded-sm px-1.5 text-sm font-medium whitespace-nowrap tabular-nums",
        styles[level],
      )}
    >
      {level === "low" && <TriangleAlert aria-hidden className="size-3.5" />}
      <span className="sr-only">{subject}: </span>
      {percent}%<span className="sr-only">, {level}</span>
    </span>
  );
}
