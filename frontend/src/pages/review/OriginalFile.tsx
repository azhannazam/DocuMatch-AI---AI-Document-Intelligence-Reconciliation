import { documentFileUrl } from "../../api/client";
import type { DocumentDetail } from "../../api/types";
import { cx } from "../../components/cx";
import { opensInBrowser } from "../../components/documentColumns";

type OriginalImageProps = { document: DocumentDetail; className?: string };

/** The uploaded photo itself, for when reading it left no page images. */
export function OriginalImage({ document, className }: OriginalImageProps) {
  const url = documentFileUrl(document.id);
  return (
    <section
      aria-label="Original file"
      className={cx("overflow-auto rounded-lg border border-line bg-sunken", className)}
    >
      <a href={url} target="_blank" rel="noopener" title="Open in a new tab">
        <img
          src={url}
          alt={`Original of ${document.original_filename}, opens in a new tab`}
          className="block h-auto w-full"
        />
      </a>
    </section>
  );
}

/** Says where to copy the values from when the page cannot show the document. */
export function OriginalNote({ document }: { document: DocumentDetail }) {
  const inBrowser = opensInBrowser(document);
  return (
    <p className="rounded-md border border-line bg-sunken px-3 py-2.5">
      There is no page image of this document.{" "}
      <a
        href={documentFileUrl(document.id, !inBrowser)}
        rel="noopener"
        {...(inBrowser ? { target: "_blank" } : { download: document.original_filename })}
        className="font-medium text-accent underline underline-offset-2 max-md:inline-block max-md:py-2.5"
      >
        {inBrowser ? "Open the file in a new tab" : "Download the file"}
      </a>{" "}
      and copy the values from there.
    </p>
  );
}
