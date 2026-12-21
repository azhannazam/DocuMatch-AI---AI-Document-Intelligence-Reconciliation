import { cx } from "./cx";

export type ButtonVariant = "primary" | "secondary" | "danger";

const variants: Record<ButtonVariant, string> = {
  primary: "bg-accent text-white hover:bg-accent-strong",
  secondary: "border border-line-strong bg-surface text-ink hover:bg-sunken",
  danger: "bg-bad text-white hover:bg-bad-strong",
};

/** Shared by buttons and by links that look like buttons. */
export function buttonClass(variant: ButtonVariant = "secondary", className?: string): string {
  return cx(
    "inline-flex min-h-9 items-center justify-center gap-2 rounded-md px-3.5 font-medium whitespace-nowrap transition-colors max-md:min-h-11 pointer-coarse:min-h-11",
    "disabled:cursor-not-allowed disabled:border-transparent disabled:bg-sunken disabled:text-muted",
    variants[variant],
    className,
  );
}

export const iconButtonClass =
  "inline-flex size-9 shrink-0 items-center justify-center rounded-md text-muted transition-colors hover:bg-sunken hover:text-ink max-md:size-11 pointer-coarse:size-11";
