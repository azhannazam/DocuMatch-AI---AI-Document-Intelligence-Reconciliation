import { ArrowLeft, ChevronLeft, ChevronRight } from "lucide-react";
import { useMemo, type ReactNode } from "react";
import { Link, useNavigate } from "react-router";
import { useBatchDocuments } from "../../api/hooks";
import type { DocumentDetail } from "../../api/types";
import { iconButtonClass } from "../../components/buttonStyles";
import { cx } from "../../components/cx";
import { useIsDesktop } from "../../hooks/useMediaQuery";
import { useShortcuts, useShortcutsEnabled } from "../../hooks/useShortcuts";

/** The way back to the list, and to the documents before and after this one. */
export function DocumentPager({ document }: { document: DocumentDetail }) {
  const { data } = useBatchDocuments(document.batch_id);
  const navigate = useNavigate();
  const [enabled] = useShortcutsEnabled();
  // Phones rarely have a keyboard, and little room.
  const shortcuts = useIsDesktop() && enabled;
  const index = data?.findIndex(({ id }) => id === document.id) ?? -1;
  const previous = index > 0 ? data?.[index - 1]?.id : undefined;
  const next = index >= 0 ? data?.[index + 1]?.id : undefined;

  useShortcuts(
    useMemo(() => {
      const open = (id: number | undefined) =>
        id === undefined ? undefined : () => void navigate(`/documents/${id}`);
      return { j: open(next), k: open(previous) };
    }, [navigate, next, previous]),
  );

  return (
    <nav aria-label="Documents of this batch" className="-mb-2 flex items-center gap-1">
      <Link
        to={`/batches/${document.batch_id}/documents`}
        className="-ml-1.5 inline-flex min-h-9 min-w-0 items-center gap-1.5 rounded-md px-1.5 text-accent underline-offset-2 hover:underline max-md:min-h-11 pointer-coarse:min-h-11"
      >
        <ArrowLeft aria-hidden className="size-4 shrink-0" />
        <span className="truncate">All documents</span>
      </Link>
      {data && index >= 0 && (
        <span className="ml-auto text-sm whitespace-nowrap text-muted">
          {index + 1} of {data.length}
        </span>
      )}
      {shortcuts && data && data.length > 1 && index >= 0 && (
        <span className="ml-3 text-sm whitespace-nowrap text-muted">
          Press <Key>K</Key> for previous, <Key>J</Key> for next
        </span>
      )}
      <PagerLink id={previous} label="Previous document" shortcut={shortcuts ? "K" : undefined}>
        <ChevronLeft aria-hidden className="size-5" />
      </PagerLink>
      <PagerLink id={next} label="Next document" shortcut={shortcuts ? "J" : undefined}>
        <ChevronRight aria-hidden className="size-5" />
      </PagerLink>
    </nav>
  );
}

function Key({ children }: { children: string }) {
  return (
    <kbd className="rounded-sm border border-line-strong bg-surface px-1 font-sans text-xs">
      {children}
    </kbd>
  );
}

type PagerLinkProps = {
  id: number | undefined;
  label: string;
  shortcut: string | undefined;
  children: ReactNode;
};

function PagerLink({ id, label, shortcut, children }: PagerLinkProps) {
  if (id === undefined) {
    return (
      <span aria-hidden className={cx(iconButtonClass, "pointer-events-none opacity-40")}>
        {children}
      </span>
    );
  }
  return (
    <Link
      to={`/documents/${id}`}
      aria-label={label}
      aria-keyshortcuts={shortcut}
      title={shortcut ? `${label} (${shortcut})` : label}
      className={iconButtonClass}
    >
      {children}
    </Link>
  );
}
