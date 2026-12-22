# Architecture

DocuMatch AI reads invoices, receipts and bank statements, extracts structured data with OCR and a
local LLM, reconciles invoices against payments with deterministic rules, and sends anything uncertain
to a person. It runs entirely on one computer and is used from browsers on the same network.

**Status:** Phases 1 to 5 are built and tested; release 1.0 waits for the owner's checks. See
[Phase 5 status](#phase-5-status) below. Progress is tracked in [development-progress.md](development-progress.md).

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
            worker --> eng["Matching and validation<br/>(rules, no LLM decisions)"]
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

## Deployment

The app runs in one of two ways. Both serve the same build of the same code on port 3000, and in both only port 3000
can be opened from another device. Step-by-step instructions are in [installation.md](installation.md).

### Native (development)

```mermaid
flowchart LR
    browser["Browser"] -->|"HOST:3000<br/>127.0.0.1, or 0.0.0.0 with -Lan"| vite
    subgraph host["Laptop"]
        vite["Vite dev server<br/>(node)"] -->|"proxies /api"| api["Backend: uvicorn<br/>127.0.0.1:8000"]
        api --> data[("data/<br/>app.db, files, exports")]
        api --> ollama["Ollama<br/>localhost:11434"]
    end
```

Started by `scripts\dev.ps1` on Windows, or `make dev-backend` and `make dev-frontend` on macOS and Linux. The backend
always listens on `127.0.0.1`; `-Lan` (or `HOST=0.0.0.0` in `.env`) opens only the frontend to the network. Uploaded
files and the database are in `data/` in the repository folder, which Git ignores.

### Docker Compose


```mermaid
flowchart LR
    browser["Laptop or phone browser"] -->|"HOST:FRONTEND_PORT<br/>default 127.0.0.1:3000"| fe

    subgraph compose["Docker Compose project"]
        fe["frontend<br/>Nginx: built app on :3000,<br/>proxies /api"] -->|"backend:8000<br/>(not published)"| be["backend<br/>FastAPI, job worker,<br/>PaddleOCR and Tesseract"]
        be --> vol[("volume documatch-data<br/>mounted at /app/data")]
        ol["ollama (optional profile)<br/>ollama/ollama"] --> olvol[("volume documatch-ollama<br/>models")]
    end

    be -->|"default: host.docker.internal:11434"| hostollama["Ollama on the host"]
    be -.->|"with the ollama profile:<br/>ollama:11434"| ol
```

| Service | Image | Ports | Storage |
|---|---|---|---|
| `backend` | Built from `backend/Dockerfile` (Python 3.11, Tesseract, PaddleOCR and its models unless built with `WITH_PADDLEOCR=0`; the evaluation dataset and `sample-data/`) | 8000, reachable only by the `frontend` container | Named volume `documatch-data` at `/app/data`: database, uploaded files, exports |
| `frontend` | Built from `frontend/Dockerfile` (Node build, then Nginx) | 3000, published on `${HOST:-127.0.0.1}:${FRONTEND_PORT:-3000}` | None |
| `ollama` (profile `ollama`, optional) | `ollama/ollama` | 11434, reachable only inside the Compose network | Named volume `documatch-ollama` for the downloaded models |

- **Ollama runs on the host by default.** There it can use the graphics card most easily. The backend reaches it at
  `host.docker.internal`, which Compose maps to the host (`extra_hosts: host-gateway`, needed on Linux). The `ollama`
  profile runs Ollama in a container instead (`docker compose --profile ollama up -d`, with
  `DOCKER_OLLAMA_BASE_URL=http://ollama:11434` in `.env`); on macOS that container has no GPU. The backend reads
  `DOCKER_OLLAMA_BASE_URL`, not `OLLAMA_BASE_URL`, because `localhost` inside a container is the container itself.
- **Data lives in a named volume, not in `./data` (decision D59).** SQLite in WAL mode relies on shared memory and file
  locks that are unreliable across the Docker Desktop file share on Windows and macOS. A named volume also keeps the
  container's data apart from the native run's `data/`, so the two never share a database. Backing up the volume is
  described in [installation.md](installation.md).
- **The database is migrated when the backend starts** (decision D15). The backend has a health check; the frontend
  starts only when the backend is healthy.
- The Nginx configuration does not buffer `/api` responses, so live updates (server-sent events) arrive at once. It sets
  no upload limit of its own; the API enforces `MAX_UPLOAD_MB` and explains a refusal.

## Components

| Component | Responsibility | State |
|---|---|---|
| Frontend | All pages. Calls only `/api/v1`. Holds no business rules; hiding a button is never a control. | Phase 1 |
| API routers | Validate requests, authenticate, authorise, shape responses. | Phase 1 |
| Services | Business logic. Each owns its database transaction and writes the audit entry inside it. | Phase 1 |
| Ingestion service | Check, hash and store uploaded files. | Phase 1 |
| Audit service | Append-only, hash-chained log; filtered reading and chain verification. | Writer in Phase 1; page and verification in Phase 4 |
| SQLite | The single source of truth for all structured data. | Phase 1 |
| File store | Original uploads at `data/files/<batch>/<document>/<sha256>.<ext>`. User filenames are never used as paths. | Phase 1 |
| Job worker | Runs queued work from the `jobs` table inside the backend process and recovers after a restart. | Phase 2 |
| OCR and extraction | Text layer or OCR, then an LLM call constrained by a JSON Schema. Bank statements and spreadsheets are read by rules. | Phase 2 |
| Live updates | Tells open pages, over server-sent events, which documents changed. | Phase 2 |
| Matching and validation | Deterministic gates, scoring, duplicate, suspicious-payment and exception rules. Batch-level jobs. | Phase 3 |
| Match assistant | The LLM reads unclear bank descriptions (a hint for finding candidates) and explains a suggestion. Never sets a status. | Phase 3 |
| Export service | Excel and PDF reports of a batch, built on their own thread from one consistent read. | Phase 4 |
| Evaluation harness | Runs the real pipeline on the labelled synthetic dataset in a temporary workspace and measures it. On its own thread, or from `evaluation/run_eval.py`. | Phase 4 |

## Backend layering

```
api/ (routers)  →  services/ (business logic)  →  repositories/ (queries)  →  SQLite
                       ├─ pipelines/  (ocr, extraction, statement, tabular; no database access)
                       ├─ engines/    (matching, twins, duplicates, suspicious, validation; pure, no database access)
                       └─ clients/    (ollama)
```

## Processing pipeline

```mermaid
flowchart LR
    U["1 Upload<br/>(Phase 1)"] --> X["2 AI extraction<br/>(Phase 2)"] --> M["3 Matching<br/>(Phase 3)"] --> V["4 Validation<br/>(Phase 3)"] --> D["5 Dashboard and export<br/>(summary in Phase 3,<br/>Excel and PDF in Phase 4)"]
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

## Matching and validation, as built in Phase 3

```mermaid
flowchart TB
    R["A person starts a matching run<br/>(or the batch's data changed)"] --> F["Facts: verified invoices, receipts,<br/>payments; earlier decisions"]
    F --> H["Match assistant (LLM, optional):<br/>reads unclear bank descriptions"]
    H --> G["Engines: twins, candidates per invoice,<br/>gates, score, allocation"]
    F --> G
    G --> P{"Every gate passed,<br/>score high, nothing doubtful?"}
    P -->|"yes"| A["AUTO_MATCHED"]
    P -->|"no"| S["SUGGESTED, with the failed checks<br/>and an AI explanation"]
    S --> P2["A person approves or rejects<br/>(APPROVED / REJECTED)"]
    G --> V["Validation: duplicates, amounts,<br/>missing items, suspicious payments"] --> X["Exceptions: a person resolves each with a note"]
    A & P2 & X --> T["recompute_statuses: invoice and<br/>payment reconciliation status"]
```

- **Only the engines create `AUTO_MATCHED`, and only a person creates `APPROVED`.** A database check refuses an automatic
  match whose gates did not all pass. AI hints help to find candidates but never make a match automatic.
- **Earlier decisions are kept.** A new run is stored as differences to the last one, so unchanged groups keep their ids;
  approved and rejected groups are never redone. `batches.data_version` marks results as out of date when data changes.
- **Exceptions** carry a `dedupe_key`, so a re-run does not duplicate them; a resolved exception reopens when its evidence
  changes.
- **The suspicious-payment rules point things out for a person. They are not fraud detection.**
- Matching a 200-invoice, 2,000-payment batch took 0.8 s through the API on the development machine.

## Reporting, audit and evaluation, as built in Phase 4

```mermaid
flowchart LR
    subgraph App["Backend process"]
      W["Document workers"]
      E["Export thread"] --> X["data/exports/&lt;batch&gt;/&lt;id&gt;.xlsx|pdf<br/>(written, then renamed)"]
      V["Evaluation thread"] --> T["Temporary workspace:<br/>own database and files,<br/>same services, deleted after"]
    end
    D["evaluation/dataset/v1<br/>documents + ground_truth.json"] --> T
    C["evaluation/run_eval.py"] --> T
    T --> R["eval_runs, eval_items<br/>evaluation/results/*.json, *.md"]
```

- **Exports** read the batch in one transaction with the same functions as the dashboard, so the figures agree. They run
  on their own thread, never block matching, and work on a closed batch. Text that a spreadsheet would run as a formula is
  neutralised.
- **The audit log** can be filtered by batch, entity, actor, action and time. An admin can recompute the whole chain; it
  finds any changed, inserted or removed entry except the removal of the newest ones, which needs the newest hash noted
  elsewhere.
- **The evaluation** runs the real OCR, model and rules over the dataset in a temporary workspace that never touches the
  user's batches, and compares the application's values before any human correction with the ground truth (spec 13.6).
  Each run records the model, prompts, OCR engine, dataset fingerprint, settings, code version and hardware.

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
    batches ||--o{ matching_runs : "is matched by"
    matching_runs |o--o{ match_groups : proposed
    batches ||--o{ match_groups : contains
    match_groups ||--o{ match_group_items : allocates
    invoices |o--o{ match_group_items : "paid by"
    receipts |o--o{ match_group_items : "paid by"
    bank_transactions |o--o{ match_group_items : pays
    batches ||--o{ exceptions : raises
    users |o--o{ match_groups : decides
    users |o--o{ exceptions : resolves
    batches ||--o{ exports : "is exported as"
    users ||--o{ exports : requests
    eval_runs ||--o{ eval_items : contains
```

`field_values` holds the quoted text, position and corrections of each value of an invoice or receipt.

`audit_log.batch_id`, `audit_log.entity_id` and `jobs.batch_id` are deliberately not foreign keys: history
must outlive the rows it describes. Migration 0003 (Phase 3) added `matching_runs`, `match_groups`, `match_group_items` and `exceptions`, plus
`batches.data_version` and `bank_transactions.ai_hints_json`. Migration 0004 (Phase 4) added `exports`, `eval_runs` and
`eval_items`.

## Security summary

- Argon2id password hashes; signed HttpOnly session cookie; login lockout after repeated failures.
- Role checks on the server for every route, and a required custom header on every write (CSRF).
- Uploads are allow-listed, checked by content as well as extension, size and page limited, stored under
  generated names and served with `nosniff`.
- LAN traffic is plain HTTP. Use the app only on a trusted network and never port-forward it.

## Phase 5 status

Phase 5 adds no new application features. It makes the app installable with Docker, checks every page on a phone, and
documents the system.

| Item | State |
|---|---|
| Docker images for the backend and frontend, `docker-compose.yml`, optional `ollama` profile | Done; tested on Windows 11 with Docker Desktop. The `ollama` profile is configured but not run |
| Docker build and Compose smoke test in GitHub Actions | Done; first run on GitHub with the release push |
| `scripts/seed_demo.py`: loads `sample-data/` into a "Demo" batch | Done, tested natively and in the container |
| Installation guide, [installation.md](installation.md) | Written |
| Phone browser pass: every page at 360 to 430 px wide, Playwright checks | Done: every route at 360 and 430 px, the core flow at 360 px |
| Architecture (this page), [evaluation.md](evaluation.md), [phone-access.md](phone-access.md), README | Written |
| Screenshots and demo video | Done: 19 screenshots and a 2 min 50 s recording of the real app |
| Offline test (spec 15.6) and a test on a clean machine | Needs the owner |
