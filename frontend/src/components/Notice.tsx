import { Info } from "lucide-react";
import type { ReactNode } from "react";

/** Calm, permanent information about the state of a page. */
export function Notice({ children }: { children: ReactNode }) {
  return (
    <div className="flex gap-2.5 rounded-md border border-line bg-sunken px-3 py-2.5">
      <Info aria-hidden className="mt-0.5 size-4.5 shrink-0 text-muted" />
      <p>{children}</p>
    </div>
  );
}
