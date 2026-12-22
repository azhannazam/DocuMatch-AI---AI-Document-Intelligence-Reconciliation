import type { ReactNode } from "react";
import { useBottomBar } from "../lib/useBottomBar";

/**
 * Buttons that stay in view at the bottom of a page, above the tab bar on phones. The stylesheet
 * keeps room for it, so it never covers content.
 */
export function ActionBar({ label, children }: { label: string; children: ReactNode }) {
  const ref = useBottomBar<HTMLDivElement>();
  return (
    <div
      ref={ref}
      role="region"
      aria-label={label}
      data-review-bar
      className="z-20 flex flex-col gap-2 border-t border-line bg-surface px-4 py-2.5 max-md:fixed max-md:inset-x-0 max-md:bottom-[calc(var(--tabbar)+var(--safe-bottom))] md:sticky md:bottom-0 md:-mx-8 md:px-8"
    >
      {children}
    </div>
  );
}
