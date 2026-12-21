import { useId, type KeyboardEvent, type ReactNode } from "react";
import { cx } from "./cx";

type TabsProps<K extends string> = {
  /** Names the group of tabs for screen readers. */
  label: string;
  tabs: { key: K; label: string; badge?: ReactNode }[];
  active: K;
  onChange: (key: K) => void;
  children: ReactNode;
};

/** Tabs above one panel. Arrow keys move between them. */
export function Tabs<K extends string>({ label, tabs, active, onChange, children }: TabsProps<K>) {
  const id = useId();

  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    const index = tabs.findIndex((tab) => tab.key === active);
    const target = {
      ArrowRight: (index + 1) % tabs.length,
      ArrowLeft: (index - 1 + tabs.length) % tabs.length,
      Home: 0,
      End: tabs.length - 1,
    }[event.key];
    const next = target === undefined ? undefined : tabs[target];
    if (!next) return;
    event.preventDefault();
    onChange(next.key);
    document.getElementById(`${id}-${next.key}`)?.focus();
  };

  return (
    <div className="flex min-w-0 flex-col gap-4">
      <div role="tablist" aria-label={label} className="flex border-b border-line">
        {tabs.map((tab) => (
          <button
            key={tab.key}
            type="button"
            role="tab"
            id={`${id}-${tab.key}`}
            aria-selected={tab.key === active}
            aria-controls={`${id}-panel`}
            tabIndex={tab.key === active ? 0 : -1}
            onClick={() => onChange(tab.key)}
            onKeyDown={onKeyDown}
            className={cx(
              "-mb-px flex min-h-11 items-center justify-center gap-2 border-b-2 px-4 focus-visible:-outline-offset-2 max-md:flex-1 max-md:px-2",
              tab.key === active
                ? "border-accent font-semibold text-accent"
                : "border-transparent hover:border-line-strong",
            )}
          >
            {tab.label}
            {tab.badge}
          </button>
        ))}
      </div>
      <div
        role="tabpanel"
        id={`${id}-panel`}
        aria-labelledby={`${id}-${active}`}
        className="flex min-w-0 flex-col gap-4"
      >
        {children}
      </div>
    </div>
  );
}
