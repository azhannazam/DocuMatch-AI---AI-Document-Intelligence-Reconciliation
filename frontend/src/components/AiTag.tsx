import { Sparkles } from "lucide-react";
import type { ReactNode } from "react";

/** Marks a value that comes from the model and not from a person. */
export function AiTag() {
  return (
    <span
      aria-hidden
      title="Read by AI"
      className="inline-block shrink-0 rounded-sm border border-info px-1 text-xs font-semibold text-info"
    >
      AI
    </span>
  );
}

/**
 * Text written by the model. It looks different from rule results on purpose: it explains, but it
 * never decides anything.
 */
export function AiNote({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section
      aria-label={`${title}, written by AI`}
      className="rounded-md border border-dashed border-info bg-info-soft px-3.5 py-2.5"
    >
      <p className="flex items-center gap-2 text-sm font-semibold text-info">
        <Sparkles aria-hidden className="size-4 shrink-0" />
        <AiTag />
        {title}
      </p>
      <div className="mt-1 wrap-anywhere whitespace-pre-line">{children}</div>
      <p className="mt-1.5 text-sm text-muted">
        Written by the AI model to help you. It can be wrong and decides nothing: the rules and you
        do.
      </p>
    </section>
  );
}
