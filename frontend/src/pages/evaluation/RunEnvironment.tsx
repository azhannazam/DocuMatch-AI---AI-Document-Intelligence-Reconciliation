import type { ReactNode } from "react";

/* The computer and the settings a run used (EvalRun.environment), in words instead of raw keys. */

type Environment = Record<string, unknown>;

const SHORT_HASH = 12;

/** Keys shown elsewhere on the page, or folded into another fact. */
const hidden = new Set(["source", "mapping_confirmed_automatically", "mappings_confirmed"]);

/** Labels of simple facts, in the order they are shown. Older runs used some other names. */
const labels: Record<string, string> = {
  cpu: "Processor",
  cpu_count: "CPU cores",
  ram_gb: "Memory",
  ram: "Memory",
  gpu: "Graphics card",
  os: "Operating system",
  python: "Python",
  python_version: "Python",
  ollama: "Ollama",
  ollama_version: "Ollama",
  ocr_primary: "Main OCR engine",
  llm_timeout_seconds: "AI time limit per request",
  llm_max_concurrency: "AI requests at a time",
  invoices_without_payment: "Invoices with no payment in the dataset",
  dataset_manifest_sha256: "Dataset fingerprint",
  durations_seconds: "Time per step",
};
const order = Object.keys(labels);

/** "matching_settings" becomes "Matching settings". */
function humanize(key: string): string {
  const words = key.replaceAll("_", " ").trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** Seconds as "45 s", "1 min 23 s" or "2 h 5 min". */
export function formatSeconds(seconds: number): string {
  if (seconds < 10) return `${Math.round(seconds * 10) / 10} s`;
  const whole = Math.round(seconds);
  if (whole < 60) return `${whole} s`;
  if (whole < 3600) return `${Math.floor(whole / 60)} min ${whole % 60} s`;
  return `${Math.floor(whole / 3600)} h ${Math.floor((whole % 3600) / 60)} min`;
}

/** Any value as plain text: never JSON. */
export function plainValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "–";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return value.toLocaleString("en-GB");
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return value.map(plainValue).join(", ");
  if (typeof value === "object") {
    return Object.entries(value)
      .map(([key, inner]) => `${humanize(key)}: ${plainValue(inner)}`)
      .join("; ");
  }
  return typeof value === "bigint" ? value.toString() : "–";
}

const isNumber = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value);

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

function simpleValue(key: string, value: unknown): ReactNode {
  switch (key) {
    case "ram_gb":
      return isNumber(value) ? `${value.toLocaleString("en-GB")} GB` : plainValue(value);
    case "llm_timeout_seconds":
      return isNumber(value) ? formatSeconds(value) : plainValue(value);
    case "dataset_manifest_sha256":
      return typeof value === "string" && value.length > SHORT_HASH ? (
        <code className="font-mono" title={value}>
          {value.slice(0, SHORT_HASH)}…
        </code>
      ) : (
        plainValue(value)
      );
    case "durations_seconds":
      return isRecord(value) ? <Durations steps={value} /> : plainValue(value);
    default:
      return plainValue(value);
  }
}

function Durations({ steps }: { steps: Record<string, unknown> }) {
  return (
    <ul className="flex flex-col">
      {Object.entries(steps).map(([step, seconds]) => (
        <li key={step}>
          {humanize(step)}: {isNumber(seconds) ? formatSeconds(seconds) : plainValue(seconds)}
        </li>
      ))}
    </ul>
  );
}

/** One sentence for the two mapping keys, or nothing when the run has neither. */
function mappingsText(environment: Environment): string | undefined {
  const count = environment.mappings_confirmed;
  if (!isNumber(count)) return undefined;
  if (count === 0) return "None needed";
  return environment.mapping_confirmed_automatically === false
    ? `Confirmed: ${count}`
    : `Confirmed automatically: ${count}`;
}

const blank = (value: unknown) => value === null || value === undefined || value === "";

export function RunEnvironment({ environment }: { environment: Environment }) {
  const keys = Object.keys(environment).filter(
    (key) => !hidden.has(key) && key !== "matching_settings" && !blank(environment[key]),
  );
  // Known facts in a fixed order, then anything new in the order the run wrote it.
  const known = order.filter((key) => keys.includes(key));
  const unknown = keys.filter((key) => !(key in labels));
  const mappings = mappingsText(environment);
  const settings = environment.matching_settings;
  const hasSettings = isRecord(settings) && Object.keys(settings).length > 0;

  if (known.length + unknown.length === 0 && !mappings && !hasSettings) return null;
  return (
    <div className="flex flex-col gap-1.5">
      <h3 className="font-semibold">Hardware and software</h3>
      <dl className="grid gap-x-6 gap-y-3 rounded-lg border border-line bg-surface px-4 py-3.5 sm:grid-cols-2 lg:grid-cols-3">
        {known.map((key) => (
          <Fact key={key} label={labels[key] ?? humanize(key)}>
            {simpleValue(key, environment[key])}
          </Fact>
        ))}
        {mappings && <Fact label="Column mappings">{mappings}</Fact>}
        {unknown.map((key) => (
          <Fact key={key} label={humanize(key)}>
            {plainValue(environment[key])}
          </Fact>
        ))}
        {hasSettings && (
          <div className="min-w-0 sm:col-span-2 lg:col-span-3">
            <dt className="sr-only">Matching settings</dt>
            <dd>
              <details>
                <summary className="cursor-pointer font-medium text-accent max-md:py-2">
                  Matching settings
                </summary>
                <dl className="mt-2 grid gap-x-4 gap-y-0.5 text-sm sm:grid-cols-[minmax(10rem,auto)_1fr]">
                  {Object.entries(settings).map(([key, value]) => (
                    <div key={key} className="contents">
                      <dt className="wrap-anywhere text-muted">{humanize(key)}</dt>
                      <dd className="wrap-anywhere max-sm:mb-1">{plainValue(value)}</dd>
                    </div>
                  ))}
                </dl>
              </details>
            </dd>
          </div>
        )}
      </dl>
    </div>
  );
}

export function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-sm text-muted">{label}</dt>
      <dd className="font-medium wrap-anywhere">{children}</dd>
    </div>
  );
}
