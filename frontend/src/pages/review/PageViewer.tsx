import { ChevronLeft, ChevronRight, ImageOff, LoaderCircle, ZoomIn, ZoomOut } from "lucide-react";
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type PointerEvent,
  type ReactNode,
} from "react";
import { pageImageUrl } from "../../api/client";
import type { DocumentDetail, Field } from "../../api/types";
import { Button } from "../../components/Button";
import { iconButtonClass } from "../../components/buttonStyles";
import { cx } from "../../components/cx";
import { fieldLabel } from "../../lib/labels";
import { boxStyle, nextZoom, scrollAfterZoom, scrollToBox, ZOOM_LEVELS } from "./viewport";

type PageViewerProps = {
  document: DocumentDetail;
  pageNumber: number;
  onPage: (page: number) => void;
  selected: string | null;
  onSelect: (field: string) => void;
  needsAttention: (field: Field) => boolean;
  /** Shown under the page, such as the value of the selected field on a phone. */
  footer?: ReactNode;
  /** To start with an enlarged page. */
  initialZoom?: number;
  className?: string;
};

/** One page image with zoom and pan, and the places where the fields were read. */
export function PageViewer(props: PageViewerProps) {
  const { document, pageNumber, onPage, selected, onSelect, needsAttention } = props;
  const { footer, initialZoom = 1, className } = props;
  const [zoom, setZoom] = useState<number>(initialZoom);
  // The image that has finished loading, so that a new page starts as "loading" by itself.
  const [loaded, setLoaded] = useState<string | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const viewRef = useRef<HTMLDivElement>(null);
  const shownZoom = useRef(zoom);
  const drag = useRef<{ x: number; y: number; left: number; top: number } | null>(null);

  const pageCount = document.pages.length;
  const source = pageImageUrl(document.id, pageNumber);
  const isLoaded = loaded === source;
  const boxes = document.fields.filter((field) => field.page === pageNumber && field.bbox);
  const selectedBox = boxes.find((field) => field.name === selected)?.bbox;

  useLayoutEffect(() => {
    const view = viewRef.current;
    if (!view || shownZoom.current === zoom) return;
    const target = scrollAfterZoom(
      { left: view.scrollLeft, top: view.scrollTop },
      { width: view.clientWidth, height: view.clientHeight },
      zoom / shownZoom.current,
    );
    shownZoom.current = zoom;
    view.scrollLeft = target.left;
    view.scrollTop = target.top;
  }, [zoom]);

  useEffect(() => {
    const view = viewRef.current;
    if (!view || !selectedBox || !isLoaded) return;
    const target = scrollToBox(
      selectedBox,
      { width: view.scrollWidth, height: view.scrollHeight },
      { width: view.clientWidth, height: view.clientHeight },
      { left: view.scrollLeft, top: view.scrollTop },
    );
    if (target) view.scrollTo(target);
  }, [selectedBox, isLoaded]);

  // Touch scrolls by itself; a mouse drags the page.
  const startDrag = (event: PointerEvent<HTMLDivElement>) => {
    if (event.pointerType !== "mouse" || event.button !== 0) return;
    if ((event.target as Element).closest("button")) return;
    const view = event.currentTarget;
    drag.current = {
      x: event.clientX,
      y: event.clientY,
      left: view.scrollLeft,
      top: view.scrollTop,
    };
    view.setPointerCapture(event.pointerId);
  };
  const moveDrag = (event: PointerEvent<HTMLDivElement>) => {
    if (!drag.current) return;
    event.currentTarget.scrollLeft = drag.current.left - (event.clientX - drag.current.x);
    event.currentTarget.scrollTop = drag.current.top - (event.clientY - drag.current.y);
  };
  const endDrag = () => {
    drag.current = null;
  };

  return (
    <section
      id="page-image"
      aria-label="Page image"
      className={cx(
        "flex min-w-0 flex-col overflow-hidden rounded-lg border border-line bg-surface",
        className,
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-x-2 border-b border-line px-1.5 py-1">
        <div className="flex items-center">
          <button
            type="button"
            aria-label="Previous page"
            disabled={pageNumber <= 1}
            onClick={() => onPage(pageNumber - 1)}
            className={cx(iconButtonClass, "disabled:opacity-40")}
          >
            <ChevronLeft aria-hidden className="size-4.5" />
          </button>
          <span aria-live="polite" className="px-1 text-sm whitespace-nowrap">
            Page {pageNumber} of {pageCount}
          </span>
          <button
            type="button"
            aria-label="Next page"
            disabled={pageNumber >= pageCount}
            onClick={() => onPage(pageNumber + 1)}
            className={cx(iconButtonClass, "disabled:opacity-40")}
          >
            <ChevronRight aria-hidden className="size-4.5" />
          </button>
        </div>
        <div className="flex items-center">
          <button
            type="button"
            aria-label="Zoom out"
            disabled={zoom <= ZOOM_LEVELS[0]}
            onClick={() => setZoom(nextZoom(zoom, -1))}
            className={cx(iconButtonClass, "disabled:opacity-40")}
          >
            <ZoomOut aria-hidden className="size-4.5" />
          </button>
          <button
            type="button"
            aria-label={`Zoom ${zoom * 100}%, fit to width`}
            title="Fit to width"
            onClick={() => setZoom(1)}
            className="min-h-9 min-w-14 rounded-md text-sm hover:bg-sunken max-md:min-h-11 pointer-coarse:min-h-11"
          >
            {zoom * 100}%
          </button>
          <button
            type="button"
            aria-label="Zoom in"
            disabled={zoom >= Math.max(...ZOOM_LEVELS)}
            onClick={() => setZoom(nextZoom(zoom, 1))}
            className={cx(iconButtonClass, "disabled:opacity-40")}
          >
            <ZoomIn aria-hidden className="size-4.5" />
          </button>
        </div>
      </div>

      <div className="relative flex min-h-0 flex-1">
        <div
          ref={viewRef}
          role="group"
          aria-label="Page, scrollable"
          // Arrow keys scroll an enlarged page only when the area can have focus.
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
          tabIndex={0}
          onPointerDown={startDrag}
          onPointerMove={moveDrag}
          onPointerUp={endDrag}
          onPointerCancel={endDrag}
          className="min-h-0 flex-1 cursor-grab overflow-auto bg-sunken focus-visible:-outline-offset-2 active:cursor-grabbing"
        >
          {failed !== source && (
            <div className="relative" style={{ width: `${zoom * 100}%` }}>
              <img
                key={`${source}#${attempt}`}
                src={source}
                alt={`Page ${pageNumber} of ${document.original_filename}`}
                draggable={false}
                onLoad={() => setLoaded(source)}
                onError={() => setFailed(source)}
                className={cx("block h-auto w-full select-none", !isLoaded && "min-h-80")}
              />
              {isLoaded &&
                boxes.map((field) => (
                  <PageBox
                    key={field.name}
                    field={field}
                    selected={field.name === selected}
                    warn={needsAttention(field)}
                    onSelect={onSelect}
                  />
                ))}
            </div>
          )}
        </div>
        {failed === source && (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 p-4 text-center">
            <ImageOff aria-hidden className="size-6 text-muted" />
            <p>This page image could not be loaded.</p>
            <Button
              onClick={() => {
                setFailed(null);
                setAttempt(attempt + 1);
              }}
            >
              Try again
            </Button>
          </div>
        )}
        {!isLoaded && failed !== source && (
          <div
            role="status"
            className="pointer-events-none absolute inset-0 flex items-center justify-center gap-2.5 text-muted"
          >
            <LoaderCircle aria-hidden className="size-5 animate-spin" />
            Loading page…
          </div>
        )}
      </div>
      {footer}
    </section>
  );
}

type PageBoxProps = {
  field: Field;
  selected: boolean;
  warn: boolean;
  onSelect: (field: string) => void;
};

function PageBox({ field, selected, warn, onSelect }: PageBoxProps) {
  if (!field.bbox) return null;
  const { text } = fieldLabel(field.name);
  return (
    <button
      type="button"
      // The fields themselves do the same for keyboards and screen readers.
      tabIndex={-1}
      aria-hidden
      onMouseDown={(event) => event.preventDefault()}
      title={text}
      data-box={field.name}
      data-selected={selected || undefined}
      onClick={() => onSelect(field.name)}
      style={boxStyle(field.bbox)}
      className={cx(
        "absolute rounded-sm outline-offset-2 transition-colors",
        selected
          ? "z-10 bg-accent/15 outline-3 outline-accent"
          : warn
            ? "bg-warn-dot/10 outline-2 outline-warn-dot outline-dashed hover:bg-warn-dot/25"
            : "outline-1 outline-accent/60 hover:bg-accent/15",
      )}
    />
  );
}
