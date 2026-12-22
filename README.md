# DocuMatch AI — AI Document Intelligence & Reconciliation

An end-to-end AI-powered document extraction and financial reconciliation platform with human-in-the-loop validation.

Upload supplier invoices, receipts, a bank statement and a transaction listing. The app reads them with OCR and a
language model that runs on your own computer, matches payments to invoices with fixed rules, lists what needs
attention, and leaves every uncertain case to a person. No cloud service or paid API is used; documents never leave
the computer.

> **Status: Phase 5 of 5 (deployment and documentation).** The application is complete; Docker, the phone layout and
> the documentation are being finished for release 1.0. See [docs/development-progress.md](docs/development-progress.md).

**Contents:** [1 Problem](#1-what-problem-does-it-solve) ·
[2 Why it is an AI application](#2-what-makes-it-an-ai-application) · [3 Architecture](#3-architecture) ·
[4 Features and screenshots](#4-features-and-screenshots) · [5 Technologies](#5-technologies) ·
[6 Installation](#6-installation) · [7 Running locally](#7-how-to-run-locally) ·
[8 Phone access](#8-how-to-access-from-a-phone) · [9 AI evaluation results](#9-ai-evaluation-results) ·
[10 Limitations and future improvements](#10-known-limitations-and-future-improvements) ·
[Documentation](#documentation)

## 1. What problem does it solve?

Checking supplier invoices against bank statements and receipts by hand is slow. Duplicate invoices, wrong or partial
amounts, invoices that were never paid and payments without an invoice are easy to overlook.

DocuMatch AI does the reading and the comparing. It turns invoices, receipts and statements into structured data,
proposes which payment pays which invoice, and points out duplicates, mismatches and missing documents. A person checks
what the app is unsure about and makes every decision the rules cannot make safely. The result is a reconciled batch
with Excel and PDF reports and a complete audit log.

The app is built for accounts payable: money going out of a business account to pay supplier invoices.

## 2. What makes it an AI application?

- **A language model reads the documents.** A local model (`qwen2.5:7b` through [Ollama](https://ollama.com)) extracts
  invoice and receipt details as JSON that must match a fixed schema. It also decides the document type when the
  keyword rules are unsure.
- **OCR reads scans and photos.** PaddleOCR (or Tesseract) turns images into text with positions, after the page has
  been straightened.
- **Every AI value is checked, not trusted.** The model must quote the text it used. The value must be found on the
  page, dates and amounts are read again from that text, and totals must add up. Each value gets a confidence score
  from these checks and the OCR quality; what the model says about its own certainty is not used. Doubtful documents go
  to a person.
- **The model helps with matching, but never decides.** It reads unclear bank descriptions to help find the right
  invoice, and explains a suggested match in plain words. Both are labelled as AI. Whether something is paid is decided
  by fixed rules (automatic matches need every rule check to pass, enforced by a database constraint) or by a person.
- **The AI is measured.** A labelled synthetic dataset of 122 documents and an evaluation harness measure accuracy on
  every run; the results are in [section 9](#9-ai-evaluation-results).

## 3. Architecture

```mermaid
flowchart LR
    laptop["Laptop browser"] & phone["Phone browser<br/>(same Wi-Fi)"] -->|":3000"| fe["Frontend<br/>React app"]
    fe -->|"proxies /api"| be["Backend<br/>FastAPI + job worker"]
    be --> pipe["OCR, extraction<br/>and checks"]
    be --> eng["Matching and<br/>validation rules"]
    pipe --> ollama["Ollama<br/>local model"]
    be --> db[("SQLite and<br/>file store")]
    eng --> review["Human review:<br/>approve, reject, correct"]
    pipe --> review
```

The browser only talks to port 3000. The frontend proxies `/api` to the backend, so neither the backend nor Ollama is
exposed to the network. All data stays in one SQLite database and a file folder on the computer.

Processing runs in five steps: upload → AI extraction → matching → validation → dashboard and export. Anything
missing, doubtful or inconsistent goes to a person at the step where it is found.

More: [docs/architecture.md](docs/architecture.md) (components, pipeline, data model, deployment) and
[docs/technical-design.md](docs/technical-design.md) (decisions and deviations from the specification).

## 4. Features and screenshots

Screenshots of the running app with the invented documents in [sample-data/](sample-data/), read by the local model.
All of them are in [docs/screenshots/](docs/screenshots/).

| | |
|---|---|
| ![Batch overview: 27 documents read, reconciled value, open exceptions and the matching summary](docs/screenshots/desktop-overview.png) | ![Document review: the scanned invoice beside the extracted values, each with its confidence](docs/screenshots/desktop-review.png) |
| Batch overview | Review: the scanned page beside the extracted values |
| ![A suggested match with every rule check, the score breakdown and the AI explanation](docs/screenshots/desktop-match-evidence.png) | ![A possible duplicate invoice, with a side-by-side comparison and the approve and reject bar](docs/screenshots/desktop-exception.png) |
| A match with its rule checks, score and AI explanation | An exception: possible duplicate invoice |
| ![Audit log after the chain check, with filters and the newest entries](docs/screenshots/desktop-audit.png) | ![Evaluation dashboard with the measured accuracy figures of a real run](docs/screenshots/desktop-evaluation.png) |
| Audit log with the chain check | Evaluation dashboard |

On a phone (390 px wide):

| | | |
|---|---|---|
| ![Batch overview on a phone](docs/screenshots/phone-overview.png) | ![Review of a scanned invoice on a phone](docs/screenshots/phone-review.png) | ![An exception with the decision bar on a phone](docs/screenshots/phone-exception.png) |
| Overview | Review | Exception |

**Demo video** (2 min 50 s, silent with captions): [docs/demo/documatch-demo.webm](docs/demo/documatch-demo.webm). It is a
scripted walk through the real app: create a batch and upload two invoices, review a scanned invoice, approve a match,
decide an exception with a note, export a PDF report, check the audit chain and open the evaluation dashboard.

**Documents**

- Batches with a currency and an optional period; closed batches are read-only
- Upload of PDF, PNG, JPG, XLSX and CSV, with content checks and detection of a file uploaded twice
- Text recognition for scans and photos (PaddleOCR, or Tesseract)
- Extraction of invoice and receipt details by the local model, and of bank transactions by fixed rules
- Column matching for spreadsheets the app does not recognise
- Review page: the document beside its values, with doubtful ones marked, to correct and verify; values can also be
  entered by hand for a document that could not be read
- Live progress, and automatic retries when the AI model is not available

**Reconciliation**

- Matching of payments and receipts to invoices by fixed rules, with a score and the reason for every check. Clear
  cases are matched automatically; doubtful ones are suggested for a person to approve or reject
- Matching by hand, including one payment for several invoices and several payments for one invoice
- Exceptions: duplicates, wrong or partial amounts, invoices without payment, payments without invoice, and payments
  worth a second look (seven rules, such as round amounts, unknown payees and repeats; each can be switched off).
  **These rules point things out; they are not fraud detection.** A person resolves each exception with a note
- Batch summary: what is reconciled, what is open, and what waits for a person

**Control and reporting**

- First-run setup, login, and three roles: admin, reviewer, viewer; user management for admins
- Matching rules and thresholds in Settings
- Excel and PDF reports of a batch, with the same figures as the dashboard
- Audit log of every change, with filters, before and after values, and a check that no entry was altered
- AI evaluation page: start a run on the labelled dataset and see the measured results and every error
- Layouts for desktop and phone

## 5. Technologies

| Area | Used |
|---|---|
| Frontend | React 19, TypeScript, Vite, Tailwind CSS 4, TanStack Query, React Router, React Hook Form, Zod |
| Backend | Python 3.11+, FastAPI, Pydantic, SQLAlchemy 2, Alembic, SQLite (WAL) |
| AI | Ollama with `qwen2.5:7b`, PaddleOCR, Tesseract, JSON Schema validation, RapidFuzz |
| Documents and reports | pdfplumber, pypdfium2, Pillow, openpyxl, pandas, ReportLab |
| Security | Argon2id password hashes, signed session cookies, CSRF header check, hash-chained audit log |
| Testing | Pytest, Hypothesis, Vitest, Testing Library, Playwright; Ruff, mypy, ESLint, Prettier |
| Delivery | Docker, Docker Compose, Nginx, GitHub Actions |

## 6. Installation

The full guide, with every step per operating system, backing up, updating and troubleshooting, is
**[docs/installation.md](docs/installation.md)**.

**What you need.** Windows 10 or 11, macOS or Linux; 16 GB RAM recommended for the 7B model; about 15 GB of free disk
for the models and images. [Ollama](https://ollama.com/download) with the model (about 4.7 GB, downloaded once):

```
ollama pull qwen2.5:7b
```

A graphics card with 8 GB makes reading much faster; without one an invoice can take minutes.

**Path A: Docker (recommended for trying the app).** Needs Docker Desktop, or Docker Engine with Compose.


```
git clone https://github.com/azhannazam/DocuMatch-AI---AI-Document-Intelligence-Reconciliation.git documatch-ai
cd documatch-ai
cp .env.example .env
docker compose up --build -d
```

Open <http://localhost:3000> and create the admin account. To load the sample documents into a batch named "Demo",
owned by that admin:

```
docker compose exec backend python scripts/seed_demo.py
```

The backend reaches the Ollama that runs on your computer. To run Ollama in a container instead, use the `ollama`
Compose profile described in the installation guide. Container data is kept in the Docker volume `documatch-data`, not
in the repository folder, so it is separate from a native installation's `data/`.

**Path B: native (for development).** Needs [Python 3.11+](https://www.python.org/downloads/) and
[Node.js 22.22+ or 24.15+](https://nodejs.org/). On Windows, in PowerShell, from the repository folder:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

This also installs PaddleOCR (about 1 GB). Add `-SkipOcr` to leave it out; scans then need
[Tesseract](https://github.com/UB-Mannheim/tesseract/wiki). On macOS or Linux: `make setup`.

To check what is installed and which models are present: `backend\.venv\Scripts\python scripts\check_env.py`
(`backend/.venv/bin/python scripts/check_env.py` on macOS or Linux).

## 7. How to run locally

**With Docker:** `docker compose up -d` starts the app and `docker compose down` stops it; the data stays in the
volume. The app is at <http://localhost:3000>.

**Natively on Windows:**

```powershell
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
```

On macOS or Linux run `make dev-backend` and `make dev-frontend` in two terminals. Open <http://localhost:3000> and
create the admin account.

**Try it.** Create a batch in USD and upload the invented documents from [sample-data/](sample-data/): 20 invoices,
5 receipts, a bank statement and a transaction listing. The spreadsheet asks you to confirm its columns once, because
it does not say which sign means money going out. Then review what the app marked, run matching, approve or reject the
suggestions, decide the exceptions and download a report.

**Run the checks.** `scripts\check.ps1` runs the same checks as CI (add `-E2E` for the browser tests), or
`make lint test e2e` on macOS or Linux. The tests replay recorded model answers, so they need neither Ollama nor a GPU.

**Your data.** When run natively, everything you upload stays in `data/`, which Git ignores; with Docker it stays in
the volume. Files are not encrypted by the app, so turn on disk encryption such as BitLocker or FileVault.

## 8. How to access from a phone

The app can be used from a phone browser on the same Wi-Fi. The laptop does all the processing.

1. Create the admin account on the laptop first.
2. Open the app to the local network: natively with `scripts\dev.ps1 -Lan`; with Docker, set `HOST=0.0.0.0` in `.env`
   and run `docker compose up -d` again.
3. Find the laptop's local address (`ipconfig` on Windows, `ipconfig getifaddr en0` on macOS, `hostname -I` on Linux).
   `dev.ps1 -Lan` prints it.
4. On the phone, open that address with port 3000, for example `http://192.168.1.100:3000`.

Limitations:

- The laptop must stay switched on, and both devices must be on the same network.
- The firewall must allow the connection: inbound TCP port 3000, on private networks only.
- The phone uses the laptop's AI processing; the model does not run on the phone.
- This does not make the application publicly accessible over the internet. Never forward the port from your router.
- Traffic is unencrypted HTTP, so use a trusted network only. Guest and corporate Wi-Fi often block devices from
  reaching each other; use a home network or the laptop's hotspot.

Firewall commands and troubleshooting: [docs/phone-access.md](docs/phone-access.md).

## 9. AI evaluation results

Measured on 2026-12-22 with `qwen2.5:7b` (prompts `invoice_v3`, `receipt_v2`), PaddleOCR, on an AMD Ryzen 7 5800X3D
with 16 GB RAM and an NVIDIA RTX 3070 Ti (8 GB), Windows 11, code version `967eb09`. Dataset: the synthetic
[v1](evaluation/dataset/v1/README.md) set of 122 documents (100 invoices, of which 30 are scans, with 10 duplicate
pairs; a bank statement; a transaction listing; 20 receipts). Processing took about 18 minutes. A second run, started
by the owner from the app's Evaluation page the same day, gave exactly the same figures.

| Measurement | Result |
|---|---|
| Invoice number accuracy | 99 % (99 of 100) |
| Total amount accuracy | 100 % (100 of 100) |
| Invoice date accuracy | 100 % (100 of 100) |
| Supplier name accuracy | 99 % (99 of 100) |
| Duplicate detection | precision 100 % (9 of 9 flagged pairs), recall 90 % (9 of 10 true pairs) |
| Transaction matching accuracy | 86 % of invoices (86 of 100); automatic matches 100 % correct (18 of 18) |
| Documents needing human review | 1.6 % (2 of 122) |
| Wrong values sent to review | 0 of 2 |

How to read them:

- **The documents are synthetic, so these results may not transfer to real documents.** Real layouts, scan quality and
  wording vary far more.
- The figures are the application's values before any human correction (the model plus the app's own checks against the
  document text), not the model alone.
- Of the 14 matching errors, 11 are a payment suggested for the exact copy of an invoice instead of the original; the two
  cannot be told apart, so both count as wrong. 20 of the 100 invoices have no payment; 14 of them count as right
  because nothing was predicted for them. Only 18 matches were automatic; the rest were suggestions for a person.
- The two wrong values (an `O` read as `0` in a scanned invoice number, and a customer name taken for the supplier) were
  **not** sent to review: confidence scoring did not catch them. The two documents that were sent to review had every
  value right.
- Ten duplicate pairs are few: one pair more or less moves recall by 10 points. The missed pair is an invoice re-issued
  under a new number and date.

Method, definitions and the full results: [docs/evaluation.md](docs/evaluation.md). Raw report:
[evaluation/results/20261222-122301-qwen2.5-7b.md](evaluation/results/20261222-122301-qwen2.5-7b.md).

## 10. Known limitations and future improvements

### Known limitations

**AI and extraction**

- The evaluation uses synthetic documents only; accuracy on real documents is not measured.
- Confidence scoring missed both wrong values in the evaluation: a misread value can look certain. Review what matters.
- English documents with a decimal point only (`1,234.56`); amounts with a decimal comma are sent to review. One
  invoice per file; credit notes and files with several invoices go to review.
- The bank statement layouts were rebuilt from memory, not from real statements. US statements split into "Deposits"
  and "Withdrawals" sections import no rows, Wise exports always need review, and a card statement with one signed
  amount column can be read with every direction reversed if nothing in the file says it is a card. Check the result
  with your own statements.
- Without a graphics card, reading an invoice can take minutes.

**Reconciliation**

- Accounts payable only. One currency per batch; amounts are never converted, and matches by hand between different
  currencies are not supported.
- Most matches are suggestions, not automatic: a payment for several invoices, or several payments for one, is only
  ever suggested.
- An invoice re-issued under a new number and date is not reported as a duplicate.
- A payment that is a little short leaves the invoice partly paid; there is no write-off.
- The suspicious-payment rules point things out for a person. They are not fraud detection.

**Security and operation**

- Traffic on the local network is unencrypted HTTP. Uploaded files are not encrypted by the app.
- Logging out cannot revoke a stolen session cookie; it stays valid until it expires.
- The audit chain check cannot detect removal of the newest entries unless the newest hash was noted elsewhere.
- The PDF report cannot show Chinese, Japanese or Korean text (shown as □; the Excel report has it).
- Tested in Chromium only, at 1440 px and at 360, 390 and 430 px phone widths. Not tested: Safari, Firefox, a real phone camera, a screen
  reader.
- Docker was tested on Windows 11 with Docker Desktop (WSL 2) only.

### Future improvements

Possible next steps, each following from a limitation above. None of them is built.

- Measure accuracy on real, anonymised documents, and add harder cases to the synthetic set.
- Make confidence scoring catch more wrong values, and measure it on a dataset with more wrong values than two.
- Detect invoices re-issued under a new number by comparing their content (the specification allows an embedding
  model; it was left out to avoid a large download).
- Find payments that cover several invoices automatically when the evidence is strong, instead of only suggesting them.
- A write-off of small differences, with a reason and an audit entry.
- Decimal commas and other languages; several invoices in one PDF; credit notes as their own document type.
- More bank statement layouts, tested on real exports.
- HTTPS on the local network, encrypted storage, and server-side sessions that logout can revoke.
- A copy of the newest audit hash kept outside the database, so that removing the newest entries is also detected.
- A PDF font that covers Chinese, Japanese and Korean.

## Documentation

| Document | Contents |
|---|---|
| [docs/installation.md](docs/installation.md) | Installation with Docker or natively, offline use, backup, troubleshooting |
| [docs/architecture.md](docs/architecture.md) | Components, processing pipeline, data model, deployment |
| [docs/technical-design.md](docs/technical-design.md) | Decisions, trade-offs and deviations from the specification |
| [docs/evaluation.md](docs/evaluation.md) | Evaluation method and the latest results |
| [docs/phone-access.md](docs/phone-access.md) | Using the app from a phone |
| [docs/api-contract.md](docs/api-contract.md) | The HTTP API |
| [docs/test-coverage.md](docs/test-coverage.md) | Which test covers each required scenario |
| [docs/development-progress.md](docs/development-progress.md) | Progress, test results and QA findings per phase |
| [evaluation/README.md](evaluation/README.md) | The evaluation harness and dataset |
| [sample-data/README.md](sample-data/README.md) | The synthetic demo documents |

## Licence

[MIT](LICENSE)
