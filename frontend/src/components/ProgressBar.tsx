import { cx } from "./cx";

type ProgressBarProps = { label: string; value: number; className?: string };

/** `value` runs from 0 to 1. */
export function ProgressBar({ label, value, className }: ProgressBarProps) {
  return (
    <progress
      aria-label={label}
      value={value}
      className={cx(
        "h-1.5 min-w-0 appearance-none overflow-hidden rounded-full bg-line [&::-moz-progress-bar]:bg-accent [&::-webkit-progress-bar]:bg-line [&::-webkit-progress-value]:bg-accent",
        className,
      )}
    />
  );
}
