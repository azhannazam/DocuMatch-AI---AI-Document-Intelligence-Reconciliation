import type { LucideIcon } from "lucide-react";

type RowActionProps = {
  icon: LucideIcon;
  /** Verb shown as text on phone cards. */
  label: string;
  /** What it acts on, so that repeated buttons can be told apart. */
  subject: string;
} & ({ onClick: () => void } | { href: string; download?: string; target?: string });

/** Icon in a table row; icon and text on a phone card. */
export function RowAction({ icon: Icon, label, subject, ...action }: RowActionProps) {
  const shared = {
    "aria-label": `${label} ${subject}`,
    title: label,
    className:
      "inline-flex min-h-9 min-w-9 shrink-0 items-center justify-center gap-1.5 rounded-md whitespace-nowrap text-muted transition-colors hover:bg-sunken hover:text-ink max-md:min-h-11 max-md:px-2.5 max-md:text-ink pointer-coarse:min-h-11 pointer-coarse:min-w-11",
  };
  const content = (
    <>
      <Icon aria-hidden className="size-4.5" />
      <span className="text-sm font-medium md:hidden">{label}</span>
    </>
  );
  if ("href" in action) {
    return (
      <a {...shared} {...action} rel="noopener">
        {content}
      </a>
    );
  }
  return (
    <button type="button" {...shared} {...action}>
      {content}
    </button>
  );
}
