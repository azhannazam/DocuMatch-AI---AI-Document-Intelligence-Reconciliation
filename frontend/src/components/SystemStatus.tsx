import { useHealth } from "../api/hooks";
import { describeHealth, type HealthSummary } from "../lib/health";
import { cx } from "./cx";
import { usePopover } from "./usePopover";

const dots: Record<HealthSummary["tone"], string> = {
  ok: "bg-ok",
  warn: "bg-warn-dot",
  bad: "bg-bad",
};

export function SystemStatus() {
  const { data } = useHealth();
  const { open, setOpen, rootRef, triggerRef, panelId } = usePopover();
  if (data === undefined) return null;
  const { tone, label, explanation } = describeHealth(data);

  return (
    <div ref={rootRef} className="relative">
      <button
        ref={triggerRef}
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        title={explanation}
        onClick={() => setOpen(!open)}
        className="flex min-h-9 items-center gap-2 rounded-md px-2 text-sm hover:bg-sunken max-md:min-h-11 pointer-coarse:min-h-11"
      >
        <span aria-hidden className={cx("size-2.5 rounded-full", dots[tone])} />
        <span className="sr-only">System status:</span>
        {label}
      </button>
      <div
        id={panelId}
        hidden={!open}
        className="absolute top-full right-0 z-40 mt-1 w-72 max-w-[calc(100vw-2rem)] rounded-lg border border-line bg-surface p-3.5 shadow-float max-md:fixed max-md:inset-x-4 max-md:top-16 max-md:w-auto"
      >
        <p aria-live="polite">{explanation}</p>
      </div>
    </div>
  );
}
