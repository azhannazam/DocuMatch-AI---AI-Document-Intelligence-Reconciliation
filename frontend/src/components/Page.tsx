import type { ReactNode } from "react";
import { useDocumentTitle } from "../hooks/useDocumentTitle";

type PageHeaderProps = { title: string; meta?: ReactNode; actions?: ReactNode };

export function PageHeader({ title, meta, actions }: PageHeaderProps) {
  useDocumentTitle(title);
  return (
    <header className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3 pb-3 ledger-rule">
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
        <h1 className="min-w-0 text-xl font-semibold wrap-anywhere">{title}</h1>
        {meta}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </header>
  );
}

/**
 * The page's main action. On phones it sits in a bar above the tab bar; the stylesheet reserves the
 * space, so it never covers content.
 */
export function PrimaryAction({ children }: { children: ReactNode }) {
  return (
    <div
      data-page-action
      className="flex gap-2 max-md:fixed max-md:inset-x-0 max-md:bottom-[calc(var(--tabbar)+var(--safe-bottom))] max-md:z-20 max-md:border-t max-md:border-line max-md:bg-surface max-md:px-4 max-md:py-2.5 max-md:*:flex-1"
    >
      {children}
    </div>
  );
}
