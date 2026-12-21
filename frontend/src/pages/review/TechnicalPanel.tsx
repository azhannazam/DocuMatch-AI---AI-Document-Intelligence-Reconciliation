import { ChevronRight } from "lucide-react";
import { useState, type ReactNode } from "react";
import { errorMessage } from "../../api/client";
import { useTechnicalDetails } from "../../api/hooks";
import type { DocumentDetail } from "../../api/types";
import { ErrorBanner } from "../../components/ErrorBanner";
import { Loading } from "../../components/Loading";
import { formatDateTime, formatDuration } from "../../lib/format";

/** Raw input and output of the pipeline. Everything is rendered as plain text. */
export function TechnicalPanel({ document }: { document: DocumentDetail }) {
  const [open, setOpen] = useState(false);
  return (
    <details
      onToggle={(event) => setOpen(event.currentTarget.open)}
      className="group/technical min-w-0 rounded-lg border border-line bg-surface"
    >
      <summary className="flex min-h-11 cursor-pointer list-none items-center gap-2 rounded-lg px-3 font-medium [&::-webkit-details-marker]:hidden">
        <ChevronRight
          aria-hidden
          className="size-4 text-muted transition-transform group-open/technical:rotate-90"
        />
        Technical details
      </summary>
      {open && <Details document={document} />}
    </details>
  );
}

function Details({ document }: { document: DocumentDetail }) {
  const { data, error, refetch } = useTechnicalDetails(document.id, true);
  const { extraction, pages, timings } = document;
  const facts: [string, ReactNode][] = [
    ...(extraction
      ? ([
          ["Model", extraction.model_name],
          ["Prompt version", extraction.prompt_version],
          ["Schema version", extraction.schema_version],
          ["Attempts", extraction.attempts],
        ] satisfies [string, ReactNode][])
      : []),
    ...Object.entries(timings).map(([stage, milliseconds]): [string, ReactNode] => [
      `Time: ${stage.replaceAll("_", " ").toLowerCase()}`,
      formatDuration(milliseconds),
    ]),
  ];

  return (
    <div className="flex min-w-0 flex-col gap-5 border-t border-line px-3 py-4">
      {facts.length > 0 && (
        <dl className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-3">
          {facts.map(([label, value]) => (
            <div key={label} className="min-w-0">
              <dt className="text-sm text-muted">{label}</dt>
              <dd className="wrap-anywhere">{value}</dd>
            </div>
          ))}
        </dl>
      )}
      {error && <ErrorBanner message={errorMessage(error)} onRetry={() => void refetch()} />}
      {!data && !error && <Loading label="Loading details…" />}
      {data && (
        <>
          <section className="flex min-w-0 flex-col gap-2">
            <h3 className="font-semibold">Text of the pages</h3>
            {data.pages.length === 0 && <p className="text-muted">No page text is stored.</p>}
            {data.pages.map(({ number, text }) => {
              const info = pages.find((page) => page.number === number);
              const source =
                info?.text_source === "OCR"
                  ? `recognised by ${info.ocr_engine === "TESSERACT" ? "Tesseract" : "PaddleOCR"}`
                  : info && "from the PDF’s own text";
              return (
                <PlainText
                  key={number}
                  title={`Page ${number}${source ? `, ${source}` : ""}`}
                  text={text}
                />
              );
            })}
          </section>
          <section className="flex min-w-0 flex-col gap-2">
            <h3 className="font-semibold">Answers of the AI model</h3>
            {data.runs.length === 0 && (
              <p className="text-muted">The AI model was not used for this document.</p>
            )}
            {data.runs.map((run) => (
              <PlainText
                key={`${run.created_at}-${run.attempt}`}
                title={`Attempt ${run.attempt}: ${run.status.replaceAll("_", " ").toLowerCase()}${run.is_current ? ", in use" : ""}`}
                note={[
                  formatDateTime(run.created_at),
                  run.model_name,
                  `prompt ${run.prompt_version}`,
                  `schema ${run.schema_version}`,
                  run.duration_ms !== null && formatDuration(run.duration_ms),
                  run.error_detail,
                ]
                  .filter(Boolean)
                  .join(" · ")}
                text={run.raw_response ?? "No answer was received."}
              />
            ))}
          </section>
        </>
      )}
    </div>
  );
}

function PlainText({ title, note, text }: { title: string; note?: string; text: string }) {
  return (
    <figure className="min-w-0">
      <figcaption className="mb-1 text-sm">
        {title}
        {note && <span className="block wrap-anywhere text-muted">{note}</span>}
      </figcaption>
      <pre
        // Long text scrolls inside its own frame, which needs focus for the arrow keys.
        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
        tabIndex={0}
        className="max-h-72 overflow-auto rounded-md border border-line bg-canvas p-2.5 font-mono text-xs wrap-anywhere whitespace-pre-wrap"
      >
        {text}
      </pre>
    </figure>
  );
}
