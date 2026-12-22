# Phase 4 contract

What the backend, the evaluation and the frontend agree on in Phase 4. It extends [api-contract.md](api-contract.md),
[phase-2-contract.md](phase-2-contract.md) and [phase-3-contract.md](phase-3-contract.md) and wins where they differ.
"Spec" is `Project_1_Technical_Specification.md`; sections 2.7–2.9, 9.10, 9.11, 11, 13 apply unless changed here.

## 1. Principles

1. Nothing in code, UI or documents states a metric that was not measured by a run (FR-EV-4). A metric with nothing to
   count is `null` and shown as "not measured", never 0 % or 100 %.
2. Metrics are computed on the values the AI produced, before any human correction (spec 13.6).
3. An export shows the same figures as the dashboard because both use the same service functions, read in one snapshot.
4. Every change to business data writes an audit entry in the same transaction (already true; keep it true).
5. The user's `data/` and `.env` are never touched by tests, scripts or the evaluation unless the user runs the app or
   `run_eval.py` themselves.

## 2. Database (migration `0004`, done)

Tables `exports`, `eval_runs`, `eval_items` as in spec 6.3, models in `app/models/reporting.py`. Added columns:
`exports.finished_at`, `exports.error_message`, `eval_runs.environment_json` (hardware, OS, versions; for reports),
`eval_runs.error_message`. Added index `ix_exports_batch(batch_id, created_at)`.
Audit actions added in `services/audit.py`: `EXPORT_REQUESTED`, `EXPORT_GENERATED`, `EXPORT_FAILED`, `EVALUATION_RUN`;
entity types `export`, `eval_run`.

## 3. Audit API

| Method | Path | Who | Notes |
|---|---|---|---|
| GET | `/audit` | any role | Filters `batch_id`, `entity_type`, `entity_id`, `actor_type`, `actor_user_id`, `action`, `occurred_from`, `occurred_to` (see below). Newest first. Paged. |
| GET | `/audit/actions` | any role | `{"actions": string[], "entity_types": string[]}`: every value the filters accept |
| GET | `/audit/verify` | admin | Recomputes the whole chain |

```ts
type AuditEntry = { id: number; occurred_at: string; actor_type: "USER" | "SYSTEM" | "AI";
  actor: UserRef | null; action: string; entity_type: string; entity_id: number | null;
  batch_id: number | null; batch_name: string | null;          // null also when the batch was deleted
  before: Record<string, unknown> | null; after: Record<string, unknown> | null;
  metadata: Record<string, unknown> | null; entry_hash: string; prev_hash: string };
type ChainCheck = { valid: boolean;
  entries: number;              // checked, up to and including the first invalid one
  total_entries: number;        // every entry in the log
  head_hash: string | null;     // the newest entry's hash; null when the log is empty
  first_invalid_id: number | null; checked_at: string };
```

- `occurred_from` and `occurred_to` are both inclusive and take either a date `YYYY-MM-DD` (a whole UTC day) or an
  ISO-8601 instant with its time zone, such as `2026-01-14T16:00:00.000Z` or `2026-01-15T00:00:00+08:00` (to the
  millisecond). The web app sends instants: the start and the end of the person's local day, in UTC. A date and time
  without a time zone, or anything else, is refused with 400 `VALIDATION_ERROR`.
- The chain check detects entries that were changed, inserted, reordered or removed from the middle. It cannot detect
  that the newest entries were removed: an administrator notes `total_entries` and `head_hash` and compares them at the
  next check (the count must not go down, and the noted hash must still be in the log).

Secrets are never in an entry (password hashes, session tokens, the session secret); add a test.

## 4. Exports

| Method | Path | Who | Notes |
|---|---|---|---|
| POST | `/batches/{id}/exports` | reviewer | Body `{"format": "XLSX" \| "PDF"}` → 202 `Export` (status `PENDING`). Allowed on a closed batch: an export changes no business data. |
| GET | `/batches/{id}/exports` | any role | Newest first, paged |
| GET | `/exports/{id}` | any role | |
| GET | `/exports/{id}/download` | any role | `READY` only, else 409 `INVALID_STATE_TRANSITION`. `Content-Disposition: attachment; filename="documatch-<batch-id>-<export-id>.xlsx"` (ASCII only) |

```ts
type ExportFormat = "XLSX" | "PDF";
type Export = { id: number; batch_id: number; format: ExportFormat; status: "PENDING" | "READY" | "FAILED";
  created_by: UserRef; created_at: string; finished_at: string | null; error_message: string | null;
  file_size_bytes: number | null };
```

- A job `GENERATE_EXPORT` (payload `{"export_id": n}`, `batch_id` set) builds the file. It does not wait for, or block,
  matching of the same batch. It reads everything in **one read transaction**. On failure the export is `FAILED` with a
  message a person can act on (E22); the user retries with a new POST. No partial file stays on disk.
- Files: `data/exports/<batch_id>/<export_id>.<xlsx|pdf>`, written to a temporary name and renamed when complete;
  removed with the batch. Never a path derived from user input.
- Audit: `EXPORT_REQUESTED` (USER) on POST; `EXPORT_GENERATED` (USER who asked, metadata `format`, `sha256`, `bytes`)
  or `EXPORT_FAILED` (SYSTEM) when the job ends.
- SSE: the batch's event stream announces export changes, so the page updates without polling (reuse `Change`).
- **XLSX** (openpyxl), spec 9.10 and FR-DA-5. Sheets in this order: `Summary`, `Matched`, `Unmatched Invoices`,
  `Unmatched Transactions`, `Exceptions`, `Audit Trail`. Frozen header row, autofilter, amounts as numbers with format
  `#,##0.00`, dates as dates. Summary has the "Generated by / at / batch" block and the figures of `BatchSummary`.
  `Matched` lists every `AUTO_MATCHED` and `APPROVED` match with one row per invoice–payment pair (match id, status,
  origin, score, invoice number, supplier, payment date, description, amount allocated, decided by, decided at).
  "Unmatched" means not `RECONCILED` and not `EXCLUDED` (so partly paid and suggested are included, with their status
  column). `Audit Trail` is this batch's audit entries, oldest first.
- **PDF** (ReportLab), A4 portrait: title with batch name, currency and period; summary tiles as a table; tables of
  unmatched invoices, unmatched transactions and exceptions (open and decided, with note and who decided); page
  numbers; footer "Generated by DocuMatch AI on <timestamp> by <user>". A closed batch with open exceptions says so.
  Long tables continue over pages; long text wraps, never overflows.
  The tiles "Invoices unmatched or partly paid" and "Payments unmatched or partly used" count as the dashboard does
  (suggested items wait for approval and are not counted); the tables list everything not reconciled, with that
  breakdown under their heading, and a Currency column. Statuses, severities and exception types are shown in words
  ("Partly paid", "Matched automatically", "Invoice without payment"), as in the web app; the Excel file keeps the
  stored values, so that its filters match the API.
- The PDF uses DejaVu Sans and DejaVu Sans Bold (bundled in `backend/app/static/fonts/`, with their licence), which
  cover Latin, Greek and Cyrillic. A character the font has no glyph for (for example Chinese) is shown as `□`, and the
  report then says once, under the title: "Some characters cannot be shown in this PDF; the Excel export has the full
  text."
- In the XLSX, text cells starting with `=`, `+`, `-`, `@`, tab or carriage return are prefixed with `'`; numbers
  stay numbers.
- Money from integer minor units only; `Decimal`, never `float` arithmetic for amounts.
- `reportlab` moves from the `dev` extra to the main dependencies.

## 5. Evaluation

### 5.1 Dataset (`evaluation/generate_dataset.py` → `evaluation/dataset/v1/`, committed)

Seeded and reproducible: the same command writes byte-identical files (fix every PDF date and id). Spec 13.6:
100 invoice PDFs from at least 5 visibly different templates, about 30 % rasterised with noise, blur and small rotation;
10 of the 100 are deliberate duplicates of others (5 exact re-renders, whose bytes differ from the original but whose
content is the same; 5 near-duplicates, e.g. `0`/`O` in the number, or same supplier, amount and date with another
number); 1 bank statement PDF and 1 transaction listing XLSX with payments for about 80 invoices plus unrelated lines,
including 5 fee-reduced payments, 3 payments that each pay several invoices and 3 invoices paid in two parts; about 20
receipts (PDF and JPG). Suppliers and people are fictional. One currency (GBP), batch period given.

Layout: `evaluation/dataset/v1/documents/...`, `ground_truth.json`, `manifest.json`
(`{"dataset_name": "documatch-synthetic", "dataset_version": "v1", "seed": n, "generator": "evaluation/generate_dataset.py", "files": {"<relative path>": "<sha256>"}}`).

`ground_truth.json` (paths relative to `documents/`; amounts in minor units; dates ISO):

```json
{
  "dataset_name": "documatch-synthetic", "dataset_version": "v1",
  "batch": {"currency": "GBP", "period_start": "2026-03-01", "period_end": "2026-04-30", "date_order": "DMY"},
  "documents": [
    {"file": "invoices/inv-001.pdf", "doc_type": "INVOICE", "template": "classic", "scanned": false,
     "invoice": {"invoice_number": "NW-2026-0042", "supplier_name": "Northwind Supplies Ltd",
                 "invoice_date": "2026-03-02", "due_date": "2026-04-01", "currency": "GBP",
                 "subtotal_minor": 10000, "tax_minor": 2000, "total_minor": 12000}},
    {"file": "receipts/rcp-01.jpg", "doc_type": "RECEIPT",
     "receipt": {"merchant_name": "…", "receipt_date": "…", "currency": "GBP", "total_minor": 1250}},
    {"file": "bank-statement.pdf", "doc_type": "BANK_STATEMENT",
     "transactions": [{"key": "S-001", "txn_date": "2026-03-05", "direction": "DEBIT", "amount_minor": 12000,
                       "description": "NORTHWIND SUPPLIES NW-2026-0042"}]},
    {"file": "transaction-listing.xlsx", "doc_type": "TRANSACTION_LISTING",
     "transactions": [{"key": "L-001", "txn_date": "…", "direction": "DEBIT", "amount_minor": 12000,
                       "description": "…", "same_payment_as": "S-001"}]}
  ],
  "duplicate_pairs": [{"files": ["invoices/inv-017.pdf", "invoices/inv-093.pdf"], "kind": "EXACT_RERENDER"}],
  "payments": [{"key": "P-001", "transactions": ["S-001", "L-001"], "kind": "EXACT",
                "allocations": [{"invoice": "invoices/inv-001.pdf", "amount_minor": 12000}]}]
}
```

`kind` of a payment: `EXACT`, `FEE_REDUCED`, `MULTI_INVOICE`, `SPLIT` (a split invoice has two payments). A payment
lists every transaction line that stands for it (statement line and its listing twin). Lines in no payment are
unrelated. A duplicate copy has no payment of its own.

### 5.2 Metrics (`backend/app/evaluation/metrics.py`, pure, unit-tested)

| Key | Definition |
|---|---|
| `invoice_number` | Invoice documents whose AI invoice number, normalised as the app normalises it, equals the truth ÷ all invoice documents (a failed or misclassified document counts as wrong) |
| `total_amount` | Same, exact in minor units |
| `invoice_date` | Same, exact date |
| `supplier_name` | Same, `rapidfuzz.fuzz.token_sort_ratio` of the app's normalised names ≥ 90 |
| `duplicates` | Over unordered pairs of invoice documents: predicted = pairs in `DUPLICATE_INVOICE` exceptions; TP, FP, FN, precision = TP/(TP+FP), recall = TP/(TP+FN) |
| `matching` | Per invoice document: predicted payments = those in its `AUTO_MATCHED` groups, else in its highest-scoring `SUGGESTED` group, else none; correct when equal to the truth (also when both are empty). `accuracy` = correct ÷ invoices. Also pair-level `precision`/`recall` of predicted (invoice, payment) pairs, and `auto_precision` = correct ÷ all `AUTO_MATCHED` pairs with the count of wrong ones |
| `human_review` | Documents in `NEEDS_REVIEW`, `FAILED` or `MAPPING_REQUIRED` after processing ÷ all documents; also the count per status |
| `review_usefulness` | Invoice documents with at least one wrong value of the four fields above that are in `NEEDS_REVIEW` or `FAILED` ÷ invoice documents with a wrong value |

Each metric is `{"value": number | null, "numerator": n, "denominator": n}` (plus the extra counts above). A
transaction maps to its payment through `key`: the runner identifies stored lines by source file, date, direction,
amount and description, and a statement line and its listing twin map to the same payment. Every compared value
becomes an `eval_items` row: `item_key` is the document path (or `a|b` for a pair, `invoice|payment` for a link),
`expected` and `actual` as text, `outcome` from the spec's list.

### 5.3 Runner (`backend/app/evaluation/runner.py`)

`run_evaluation(dataset_dir, settings, engines, progress) -> EvaluationResult` runs the real pipeline in a **temporary,
isolated workspace** (its own data directory and SQLite database; never the app's): one batch with the dataset's
currency, period and date order; every document uploaded through the same service the upload endpoint uses; processed
by the same document processor; listings confirmed with the suggested column mapping (the only human-like step,
recorded in the result as `"mapping_confirmed_automatically": true`); matching run once; then the values the application produced are read and the metrics computed. These are
`field_values.final_value` of documents nobody corrected: the model's answer after the application's own checks against
the document text, so the figures measure the whole system before any human correction, not the model alone. The temporary workspace is deleted afterwards.
The result also holds `model_name`, `prompt_version` (all prompt files used, e.g. `invoice_v3+receipt_v2+…`),
`ocr_engine` (the engine actually used, as recorded per document; `mixed: …` when it differs), `git_commit` (with
`-dirty` when the tree has changes; null when git is unavailable), `environment` (CPU, RAM, GPU name if `nvidia-smi`
reports one, OS, Python, Ollama version), durations and the dataset's name and version.

### 5.4 In the app

| Method | Path | Who | Notes |
|---|---|---|---|
| POST | `/evaluation/runs` | admin | Body `{"dataset_version": "v1"}` (optional, default the newest). 202 `EvalRun` (`RUNNING`). 409 `JOB_ALREADY_RUNNING` when a run is going; 409 `INVALID_STATE_TRANSITION` with a clear message when the dataset is missing or the model is not available |
| GET | `/evaluation/runs` | any role | Newest first, paged, headline metrics included |
| GET | `/evaluation/runs/{id}` | any role | Run with all metrics and environment |
| GET | `/evaluation/runs/{id}/items` | any role | Filters `metric_group`, `outcome`; paged |
| GET | `/evaluation/datasets` | any role | `[{"version": "v1", "documents": n, "available": true}]` |

```ts
type Metric = { value: number | null; numerator: number; denominator: number };
type EvalMetrics = { invoice_number: Metric; total_amount: Metric; invoice_date: Metric; supplier_name: Metric;
  duplicates: Metric & { precision: number | null; recall: number | null; tp: number; fp: number; fn: number };
  matching: Metric & { precision: number | null; recall: number | null; auto_precision: number | null;
                       auto_pairs: number; wrong_auto_pairs: number };
  human_review: Metric & { by_status: Record<string, number> }; review_usefulness: Metric };
type EvalRun = { id: number; status: "RUNNING" | "SUCCEEDED" | "FAILED"; dataset_name: string; dataset_version: string;
  model_name: string; prompt_version: string; ocr_engine: string; git_commit: string | null; n_documents: number;
  started_at: string; finished_at: string | null; progress: number | null;      // 0..1 while running
  metrics: EvalMetrics | null; environment: Record<string, unknown> | null; error_message: string | null;
  source: "APP" | "CLI" };   // source from environment_json
type EvalItem = { id: number; metric_group: string; item_key: string; expected: string | null; actual: string | null;
  outcome: string };
```

- Job `RUN_EVALUATION` (`batch_id` NULL), at most one at a time. It is run by **one dedicated thread**, not by the
  document workers, so the app keeps processing uploads (both share the model, so both are slower meanwhile).
- A run still `RUNNING` when the app starts is marked `FAILED` ("The application stopped during the run."), not repeated.
- Audit `EVALUATION_RUN` (USER who started it; metadata: dataset version, model, outcome) when it ends.
- Events: a global SSE change `evaluation` lets the dashboard refresh.
- Settings: `EVAL_DATASET_DIR` (default `<repository>/evaluation/dataset`, a folder of versions). Add to `.env.example`.

### 5.5 Command line (`evaluation/run_eval.py`)

`backend\.venv\Scripts\python evaluation\run_eval.py [--dataset-version v1] [--no-store]` runs the same runner with the
settings from `.env`, writes `evaluation/results/<run-id>.json` and `.md` (`run-id` = `YYYYMMDD-HHMMSS-<model>` made
filename-safe), and unless `--no-store` stores the run in the app's database (`DATA_DIR`), so that the dashboard shows
it. It prints progress and the metrics. The `.md` gives model, prompt version, OCR engine, hardware, date, git commit,
every metric with numerator and denominator, the failed items, and the sentence that synthetic results may not
transfer to real documents.

## 6. Frontend

Routes: `/audit`, `/evaluation`, `/batches/:id/exports`. Sidebar: Batches, Evaluation, Audit, Settings. Batch navigation
gains **Exports**; the overview's existing area gets an **Export** link to the exports page.
Names that E2E tests rely on: audit h1 `Audit log`, button `Verify chain` (admin only), filter labels `Action`,
`Actor`, `From`, `To`; exports h1 `Exports`, buttons `Export Excel`, `Export PDF`, link `Download`; evaluation h1
`Evaluation`, button `Start run` (admin only), metric tiles titled `Invoice number accuracy`, `Total amount accuracy`,
`Duplicate precision`, `Duplicate recall`, `Matching accuracy`, `Documents needing review`.

- Audit: filterable timeline (cards on phones), entry detail showing before and after side by side with changed keys
  highlighted, the hash (shortened, full on demand). Verify shows the result in words.
- Evaluation: run selector; headline tiles with value **and** numerator/denominator; a bar chart per metric across
  runs; table of failed items (expected vs actual) filterable by metric; the run's model, prompt version, OCR engine,
  commit, hardware and date; "Start run" with a confirmation that says it takes a while. With no runs: an empty state
  that says no evaluation has been run yet and shows no numbers. The bar chart is plain SVG/CSS with text values, not a
  chart library (D49).
- Exports: generate Excel or PDF, list previous exports with status, size, who and when, Download; failed exports
  show the message and a retry.
- Every list has loading, empty and error states; works at 390 px and 1440 px; labels and contrast as before.

## 7. Tests (spec 13.2–13.5, 11.1)

Every item of spec 13.2, 13.3, 13.5 and 11.1 is either covered by a named test or listed as not applicable with the
reason, in a table in `docs/development-progress.md` (Phase 4, "Test coverage of spec 13 and 11.1").
