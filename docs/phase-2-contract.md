# Phase 2 contract

What the pipelines, the backend services and the frontend agree on. It extends
[api-contract.md](api-contract.md); everything there still holds unless changed here.

## 1. Pipelines (`backend/app/pipelines`, `clients/ollama.py`)

Plain synchronous functions and classes, called from worker threads. No database access, no global state other
than lazily loaded OCR models. Types are in `pipelines/types.py`.

```python
# ocr.py
class PageReader:
    def __init__(self, primary: OcrEngine, language: str) -> None: ...
    def read(self, path: Path, mime_type: str, image_dir: Path,
             on_page: Callable[[int, int], None]) -> tuple[PageText, ...]
        # Writes image_dir/<n>.png for every page (about 150 DPI, display only) and calls on_page(done, total).
# classify.py
def classify(pages, ask_llm: Callable[[str, list[str]], str | None] | None) -> DocType      # UNKNOWN when unclear
# extraction.py
class Extractor:
    def __init__(self, llm: OllamaClient) -> None: ...
    def extract(self, doc_type: DocType, pages, batch_currency: str, date_order: DateOrder | None
                ) -> tuple[ExtractionResult, tuple[ExtractionAttempt, ...]]                    # raises ExtractionFailedError
    def needs_review(self, doc_type: DocType, result: ExtractionResult) -> bool
# statement_pdf.py
def read_statement(path: Path, pages, date_order, extractor: Extractor
                   ) -> tuple[StatementResult, tuple[ExtractionAttempt, ...]]
# tabular.py
def read_sheets(path: Path, mime_type: str) -> tuple[Sheet, ...]                               # raises PipelineError
def suggest_mapping(sheet: Sheet, date_order) -> tuple[ColumnMapping | None, list[str]]        # and what is unclear
def import_rows(sheet: Sheet, mapping: ColumnMapping) -> StatementResult
# normalise.py
identifier(text) -> str | None      # INV-2026/0042 -> INV20260042
party_name(text) -> str | None      # Northwind Supplies Ltd. -> northwind supplies
amount_to_minor(text) -> int | None # Decimal only; rejects "1.234,50"
minor_to_text(minor) -> str         # 108000 -> "1080.00"
parse_date(text, order) -> tuple[str | None, str | None]   # ISO date, or None and the reason
# clients/ollama.py
class OllamaClient:                 # keeps status(); adds
    model: str
    def chat(self, system: str, user: str, schema: dict, *, num_ctx: int) -> str     # raises PipelineError
```

`PipelineError.code` values: `CORRUPT_FILE`, `PDF_ENCRYPTED`, `OCR_NO_TEXT`, `OCR_UNAVAILABLE`,
`LLM_UNAVAILABLE` (retryable), `LLM_TIMEOUT`, `MODEL_NOT_FOUND`, `SCHEMA_ERROR`, `NO_TABLE_FOUND`, `EMPTY_FILE`.

Phase 2 has **no confidence scores**: they are Phase 3. A document needs review when a critical field (invoice:
number, supplier, date, total; receipt: payment date, amount) is missing or is not found in the document text, or
when there are document-level `issues`.

## 2. Database (migration `0002`)

The specification's tables `document_pages`, `extraction_runs`, `invoices`, `invoice_line_items`, `receipts`,
`bank_transactions`, `field_values` and `column_mapping_profiles`, plus three columns the specification needs but
does not define:

- `documents.version INTEGER NOT NULL DEFAULT 1`: optimistic locking (E17). Increases with every change to the document or its data.
- `documents.issues_json TEXT`: what a reviewer should look at.
- `batches.date_order TEXT CHECK (date_order IN ('DMY','MDY'))`: how to read 03/04/2026; null sends such dates to review (E13).

`tokens_json` and `bbox_json` hold boxes as page fractions.

## 3. Jobs

- An upload creates a `PROCESS_DOCUMENT` job in the same transaction; the document is `QUEUED` and the response has its `job_id`. Documents left `UPLOADED` by Phase 1 are queued at startup.
- Two workers in the backend process; one LLM call at a time (`LLM_MAX_CONCURRENCY`).
- At startup every `RUNNING` job is requeued, because only one process runs jobs. An attempt counts when it starts, so a file that crashes the process fails after 3 tries instead of looping.
- Results are stored in one transaction that replaces earlier ones, and only if the document still exists and the job is still the current one.
- Batch status: `PROCESSING` while it has queued or running jobs, then `OPEN`. (`READY_FOR_REVIEW` needs matching, Phase 3.) **Uploads are allowed while `PROCESSING`**, unlike in the specification: files arrive one request at a time and the first would block the rest.
- Closing or deleting a batch, and deleting a document, is refused (409 `INVALID_STATE_TRANSITION`) while a job of it is `RUNNING`; queued jobs are cancelled.

## 4. API

New error codes: 503 `LLM_UNAVAILABLE`, `MODEL_NOT_FOUND` are used on documents (`error_code`), not as responses.
409 `INVALID_STATE_TRANSITION` is also the answer to a stale `version`; its message says someone else changed the document.

```ts
type Batch = /* Phase 1 */ & { date_order: "DMY" | "MDY" | null };         // also in POST and PATCH; optional
type Document = /* Phase 1 */ & { version: number; job: JobRef | null };    // job: latest one if queued or running
type JobRef = { id: number; status: "QUEUED" | "RUNNING"; progress: number; run_after: string; attempts: number;
                last_error: string | null };                                // last_error explains a retry

type Field = { name: string; ai_value: string | null; final_value: string | null; confidence: null;
               is_grounded: boolean | null; is_critical: boolean; page: number | null;
               bbox: [number, number, number, number] | null;               // page fractions
               was_corrected: boolean; issue: string | null };
type LineItem = { line_no: number; description: string | null; quantity: number | null;
                  unit_price: string | null; amount: string | null };       // money as "100.00"
type Transaction = { id: number; document_id: number; line_no: number; source_type: "BANK_STATEMENT" | "TRANSACTION_LISTING";
                     txn_date: string; value_date: string | null; description: string; reference: string | null;
                     direction: "DEBIT" | "CREDIT"; amount_minor: number; amount: string;
                     balance_minor: number | null; balance: string | null; currency: string; was_corrected: boolean };

type DocumentDetail = Document & {
  batch: { id: number; name: string; status: BatchStatus; currency: string };
  issues: string[];
  fields: Field[];                      // empty unless INVOICE or RECEIPT has been extracted
  line_items: LineItem[];               // invoices
  transaction_count: number;            // statements and listings
  import_report: { imported: number; skipped: { row: number; reason: string }[] } | null;
  extraction: { model_name: string; prompt_version: string; schema_version: string; attempts: number } | null;
  pages: { number: number; text_source: "TEXT_LAYER" | "OCR"; ocr_engine: "PADDLEOCR" | "TESSERACT" | null;
           mean_confidence: number | null }[];
  timings: Record<string, number>;      // milliseconds per stage
  verified_by: { id: number; display_name: string } | null; verified_at: string | null };
```

| Method and path | Role | Body | Success |
|---|---|---|---|
| GET `/documents/{id}` | any | | `DocumentDetail` |
| GET `/documents/{id}/technical` | any | | `{pages: [{number, text}], runs: [{attempt, status, model_name, prompt_version, schema_version, raw_response, error_detail, duration_ms, is_current, created_at}]}` |
| GET `/documents/{id}/pages/{n}/image` | any | | PNG |
| GET `/documents/{id}/transactions` | any | paging | list of `Transaction` |
| PATCH `/documents/{id}` | reviewer | `{version, doc_type}` | `DocumentDetail`, queued again |
| PATCH `/documents/{id}/fields` | reviewer | `{version, fields?: [{name, value}], line_items?: [{description, quantity, unit_price, amount}], transactions?: [{id, txn_date?, description?, reference?, direction?, amount?}]}`; `value` null clears; `line_items` replaces all | `DocumentDetail` |
| POST `/documents/{id}/verify` | reviewer | `{version}` | `DocumentDetail`, `VERIFIED`. 400 if a critical field is empty |
| POST `/documents/{id}/reprocess` | reviewer | `{version}` | `DocumentDetail`, `QUEUED`. Replaces corrections |
| GET `/documents/{id}/mapping` | any | `?sheet=` | `Mapping`, below. 409 for other file kinds |
| PUT `/documents/{id}/mapping` | reviewer | `{version, sheet, columns, date_format, amount_style, negative_is_debit, save_as_profile?: string}` | `DocumentDetail`, rows imported |
| GET `/batches/{id}/invoices` | any | paging, `q` (number or supplier) | `{id, document_id, filename, document_status, invoice_number, supplier_name, invoice_date, due_date, currency, total_minor, total}` |
| GET `/batches/{id}/receipts` | any | paging, `q` | `{id, document_id, filename, document_status, receipt_number, payee_name, payment_date, currency, amount_minor, amount}` |
| GET `/batches/{id}/transactions` | any | paging, `q`, `direction`, `source_type` | list of `Transaction` plus `filename` |
| GET `/batches/{id}/events` | any | | Server-sent events, below |
| GET `/jobs/{id}` | any | | `{id, job_type, status, progress, attempts, last_error, batch_id}` |
| POST `/jobs/{id}/cancel` | reviewer | | queued jobs only; the document becomes `FAILED` with `CANCELLED` |

```ts
type Mapping = { sheets: string[]; sheet: string; header_row: number; headers: string[];
                 preview: { row: number; cells: string[] }[];               // first 20 rows
                 columns: Record<string, string>; date_format: string | null; amount_style: string | null;
                 negative_is_debit: boolean; unclear: string[]; profile_name: string | null };
```

Mapping targets: `txn_date` and `description` are required; plus `amount` (`SIGNED`), `amount` and `type`
(`AMOUNT_PLUS_TYPE`), or `debit` and `credit` (`DEBIT_CREDIT_COLUMNS`); optional `value_date`, `reference`, `balance`.
Date formats offered: `%Y-%m-%d %d/%m/%Y %m/%d/%Y %d-%m-%Y %d %b %Y %d.%m.%Y %d/%m/%y %m/%d/%y`.
A file whose columns are all clear, or that matches a saved profile, is imported without asking. Otherwise the
document becomes `MAPPING_REQUIRED`.

**Events.** `event: change` with `data: {"document_id": 101, "status": "OCR_RUNNING", "progress": 0.4}` whenever a
document's status or progress changes, and `document_id: null` when only the batch changed or so much changed that everything should be reloaded. A comment line every
15 seconds keeps the connection open. Events only say what to reload; clients also reload after reconnecting,
and poll every 3 seconds while there is no connection and work is running. The stream ends when the session does.

**Field names.** Invoice: `invoice_number, supplier_name, supplier_tax_id, supplier_address, invoice_date, due_date,
currency, subtotal, tax, total, po_number`. Receipt: `receipt_number, payee_name, payment_date, amount, currency,
payment_method, reference_text, referenced_invoice_number`.

After a correction the arithmetic is checked again: a new problem appears in `issues` and moves an `EXTRACTED` document to
`NEEDS_REVIEW`. Line item prices and amounts may be negative (discounts). `unclear` holds sentences for the user.

Corrections must be valid (`^\d+(\.\d{1,2})?$`, an ISO date, a 3-letter code), are audited as `FIELD_CORRECTED` with before
and after, keep `ai_value`, and return a `VERIFIED` document to `NEEDS_REVIEW`. Audit entries by the pipeline use the actor type `AI` for
extraction and `SYSTEM` otherwise.

## 5. Frontend routes

`/documents/:id` (review), `/documents/:id/mapping`, `/batches/:id/data` (tabs: Invoices, Receipts, Transactions).
E2E relies on these names: review page h1 = file name; fields labelled `Invoice number`, `Supplier`, `Supplier tax ID`,
`Supplier address`, `Invoice date`, `Due date`, `Currency`, `Subtotal`, `Tax`, `Total`, `PO number`; buttons `Save corrections`,
`Mark verified`, `Process again`; phone tabs `Image` and `Fields`; mapping page h1 `Match columns`, button `Import rows`;
data page h1 `Data`, tabs `Invoices`, `Receipts`, `Transactions`; status chips `Queued`, `Reading`, `Extracting`, `Columns needed`,
`Extracted`, `Needs review`, `Verified`, `Failed`.

## Amendments after QA

**Pipelines.** `TransactionRow.currency` is the printed currency (row, column heading or account), else `None`.
`StatementResult.opening_minor` / `closing_minor` are the printed balances. `ExtractedField.model_value` is the model's
answer when the pipeline replaced it; it is stored as `ai_value`.

**Entering data by hand.** `POST /documents/{id}/manual` (reviewer) `{version, doc_type}` → document detail. For a document
that has no data yet and is not being processed: status `UPLOADED`, `QUEUED`, `FAILED` or `MAPPING_REQUIRED`, or
`NEEDS_REVIEW` without fields and transactions (e.g. type `UNKNOWN`). A waiting job is cancelled, the error is cleared, and
the document becomes `NEEDS_REVIEW` with `doc_type_source: USER`: an invoice or receipt with every field empty
(`ai_value: null`), or a statement without rows. Otherwise `409 INVALID_STATE_TRANSITION`. Spreadsheets accept only
`BANK_STATEMENT` and `TRANSACTION_LISTING` (`400`).

**Transactions.** `PATCH /documents/{id}/fields` additionally accepts
- in `transactions[]`: `value_date` (null clears it) and `balance` (may be negative; null clears it);
- `new_transactions[]`: `{txn_date, description, direction, amount, reference?, value_date?, balance?, before_id?}`.
  The row goes above transaction `before_id`, or to the end. Following rows are renumbered;
- `deleted_transactions[]`: transaction ids.

Errors name `new_transactions.<index>.<field>` or `deleted_transactions.<id>`. A statement without transactions cannot be
verified (`400`, field `transactions`).

**Currency.** A transaction keeps its printed currency. When that is not the batch's, the document needs review.

**Shortcuts.** On the review page `J` / `K` open the next / previous document (not while typing).
