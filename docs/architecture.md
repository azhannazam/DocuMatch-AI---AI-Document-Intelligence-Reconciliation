# Architecture

DocuMatch AI reads invoices, receipts and bank statements, extracts structured data with OCR and a
local LLM, reconciles invoices against payments with deterministic rules, and sends anything uncertain
to a person. It runs entirely on one computer and is used from browsers on the same network.

**Status:** Phase 2 (AI integration). Sections marked *planned* describe the target design, not existing code.
Progress is tracked in [development-progress.md](development-progress.md).

## System overview

```mermaid
flowchart TB
    laptop["Laptop browser"] & phone["Phone browser<br/>(same Wi-Fi)"] -->|":3000"| fe

    subgraph host["Laptop"]
        fe["Frontend<br/>React + TypeScript<br/>Vite in development, Nginx in Docker"]
        fe -->|"proxies /api"| api

        subgraph be["Backend process, 127.0.0.1:8000"]
            api["API routers"] --> svc["Services"]
            svc --> audit["Audit writer"]
            worker["Job worker"] --> pipe["OCR and extraction"]
            worker --> eng["Matching and validation<br/>(planned, Phase 3)"]
        end

        svc --> db[("SQLite, WAL<br/>data/app.db")]
        audit --> db
        svc -->|"queues jobs"| worker
        worker --> db
        svc --> files[("File store<br/>data/files")]
        pipe --> files
        pipe --> ollama["Ollama :11434<br/>local LLM"]
        api -->|"availability check"| ollama
    end
```

The browser only ever talks to port 3000. The frontend server proxies `/api`, so a phone needs a single
address, there is no cross-origin traffic, and neither the backend nor Ollama is exposed to the network.

## Components

| Component | Responsibility | State |
|---|---|---|
| Frontend | All pages. Calls only `/api/v1`. Holds no business rules; hiding a button is never a control. | Phase 1 |
| API routers | Validate requests, authenticate, authorise, shape responses. | Phase 1 |
| Services | Business logic. Each owns its database transaction and writes the audit entry inside it. | Phase 1 |
| Ingestion service | Check, hash and store uploaded files. | Phase 1 |
| Audit service | Append-only, hash-chained log. | Writer in Phase 1; viewer in Phase 4 |
| SQLite | The single source of truth for all structured data. | Phase 1 |
| File store | Original uploads at `data/files/<batch>/<document>/<sha256>.<ext>`. User filenames are never used as paths. | Phase 1 |
| Job worker | Runs queued work from the `jobs` table inside the backend process and recovers after a restart. | Phase 2 |
| OCR and extraction | Text layer or OCR, then an LLM call constrained by a JSON Schema. Bank statements and spreadsheets are read by rules. | Phase 2 |
| Live updates | Tells open pages, over server-sent events, which documents changed. | Phase 2 |
| Matching and validation | Deterministic gates, scoring, duplicate and exception rules. | Planned, Phase 3 |
| Evaluation harness | Measures the pipeline against synthetic ground truth. | Planned, Phase 4 |

## Backend layering

```
api/ (routers)  →  services/ (business logic)  →  repositories/ (queries)  →  SQLite
                       ├─ pipelines/  (ocr, extraction, statement, tabular; no database access)
                       ├─ engines/    (planned: matching, validation)
                       └─ clients/    (ollama)
```

## Processing pipeline

```mermaid
flowchart LR
    U["1 Upload<br/>(Phase 1)"] --> X["2 AI extraction<br/>(Phase 2)"] --> M["3 Matching<br/>(planned)"] --> V["4 Validation<br/>(planned)"] --> D["5 Dashboard and export<br/>(planned)"]
    X -->|"missing, not found<br/>or does not add up"| H["Human review"]
    M -->|"ambiguous or a gate fails"| H
    V -->|"exceptions"| H
    H --> D
```

**The trust boundary.** The LLM turns document text into candidate field values and nothing else. Whether
an invoice is paid is decided by deterministic rules or by a person. The LLM has no tools, cannot change a
status, and its output must pass schema validation and a check that the value appears in the document.
From Phase 3 a database constraint also refuses an automatic match whose rule checks did not all pass.

## Upload, as built in Phase 1

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as API
    participant S as Ingestion service
    participant F as File store
    participant D as SQLite
    B->>A: POST /batches/1/documents
    A->>A: Session, role and CSRF header
    A->>S: files, chosen type
    S->>S: Size, extension and content agree, page count, SHA-256
    S->>D: Begin, check batch is OPEN and hash is new
    S->>D: Insert document and audit entry
    S->>F: Write file
    S->>D: Commit (a failure removes the file)
    A-->>B: 202 accepted[] and rejected[]
```

## Processing a document, as built in Phase 2

```mermaid
flowchart TB
    Q["Job queued at upload"] --> K{"File type"}
    K -->|"PDF or image"| T{"Usable text layer?"}
    T -->|"yes"| L["Text with positions"]
    T -->|"no"| O["Straighten, then PaddleOCR<br/>or Tesseract"] --> L
    L --> C["Classify: rules, then the LLM if unsure"]
    C -->|"invoice, receipt"| E["LLM answer limited by a JSON Schema<br/>up to 3 attempts"]
    E --> G["Checks: schema, quoted text on the page,<br/>dates and amounts read again, totals add up"]
    C -->|"bank statement"| S["Table rows read by rules,<br/>checked against the running balance"]
    K -->|"XLSX, CSV"| P["Suggested column mapping"] -->|"columns or dates unclear"| A["A person confirms"] --> R["Rows read by rules"]
    P -->|"clear"| R
    G & S & R --> D{"Anything missing, not found<br/>or inconsistent?"}
    D -->|"no"| X["EXTRACTED"]
    D -->|"yes"| N["NEEDS_REVIEW: a person corrects and verifies"]
```

Money is stored as whole minor units (sen, cents) and never as a decimal fraction. If Ollama is unavailable, the job
waits and tries again; the rest of the app keeps working.

## Data model


```mermaid
erDiagram
    users ||--o{ batches : creates
    users ||--o{ documents : uploads
    batches ||--o{ documents : contains
    users ||--o{ audit_log : "acts in"
    users ||--o{ settings : updates
    jobs }o..o| batches : "refers to"
    documents ||--o{ document_pages : "has text of"
    documents ||--o{ extraction_runs : "was read by"
    users |o--o{ field_values : corrects
    documents ||--o| invoices : yields
    invoices ||--o{ invoice_line_items : contains
    documents ||--o| receipts : yields
    documents ||--o{ bank_transactions : yields
    column_mapping_profiles
```

`field_values` holds the quoted text, position and corrections of each value of an invoice or receipt.

`audit_log.batch_id`, `audit_log.entity_id` and `jobs.batch_id` are deliberately not foreign keys: history
must outlive the rows it describes. Later phases add matching, exception, export and evaluation tables, each through its own migration.

## Security summary

- Argon2id password hashes; signed HttpOnly session cookie; login lockout after repeated failures.
- Role checks on the server for every route, and a required custom header on every write (CSRF).
- Uploads are allow-listed, checked by content as well as extension, size and page limited, stored under
  generated names and served with `nosniff`.
- LAN traffic is plain HTTP. Use the app only on a trusted network and never port-forward it.
