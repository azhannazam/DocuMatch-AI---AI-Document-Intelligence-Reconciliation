# DocuMatch AI — AI Document Intelligence & Reconciliation

An end-to-end AI-powered document extraction and financial reconciliation platform with human-in-the-loop validation.

> **Status: Phase 4 of 5 (engineering quality).** Upload invoices, receipts and bank statements; the app reads them,
> matches payments to invoices and lists what needs attention, and you decide. Reports, the audit log and a measured AI
> evaluation are in. Docker and the full documentation come in Phase 5.
> See [docs/development-progress.md](docs/development-progress.md).

## What problem does it solve?

Checking invoices against bank statements and receipts by hand is slow, and duplicates, wrong amounts and
missing documents are easy to overlook. DocuMatch AI is being built to do the reading and comparing, and to
leave uncertain cases to a person.

## What makes it an AI application?

A language model running on your own computer reads invoices and receipts and extracts their details. Every value is
checked against the document, and doubtful ones are shown to a person. It also reads unclear bank descriptions to help
find the right invoice, and explains close calls in plain words; both are labelled as AI. The model never decides whether
something is paid: fixed rules or a person do that.

## Architecture

See [docs/architecture.md](docs/architecture.md) for diagrams and
[docs/technical-design.md](docs/technical-design.md) for decisions.

```
Laptop or phone browser → Frontend :3000 → Backend 127.0.0.1:8000 → SQLite and file store
                                                                  → Ollama (local AI)
```

## Features available now

- First-run setup, login, and three roles: admin, reviewer, viewer
- Batches with a currency and an optional period; closed batches are read-only
- PDF, PNG, JPG, XLSX and CSV upload with content checks and duplicate detection
- Text recognition for scans and photos (PaddleOCR, or Tesseract)
- Extraction of invoice and receipt details by a local AI model, and of bank transactions by fixed rules
- Review page: the document beside its values, with doubtful ones marked, to correct and verify
- Column matching for spreadsheets the app does not recognise
- Live progress, and automatic retries when the AI model is not available
- Matching of payments and receipts to invoices by fixed rules, with a score and the reason for every check; clear cases
  are matched automatically, doubtful ones are suggested for a person to approve or reject; matching by hand
- Exceptions: duplicates, wrong or partial amounts, invoices without payment, payments without invoice, and payments
  worth a second look (round amounts, unknown payees, repeats). **These rules point things out; they are not fraud
  detection.**
- Batch summary: what is reconciled, what is open, and the next step
- Matching rules and thresholds in Settings
- Excel and PDF reports of a batch, with the same figures as the dashboard
- Audit log of every change, with filters, before and after values, and a check that no entry was altered
- AI evaluation: a labelled synthetic dataset, a runner, and a dashboard of the measured results
- Layouts for desktop and phone

## Technologies

React, TypeScript, Vite, Tailwind CSS · Python, FastAPI, SQLAlchemy, Alembic, SQLite · Ollama (Qwen 2.5), PaddleOCR, Tesseract · Pytest, Vitest, Playwright

## Install (Windows 10/11)

You need [Python 3.11+](https://www.python.org/downloads/) and [Node.js 22.22+ or 24.15+](https://nodejs.org/), and
[Ollama](https://ollama.com/download) with its model (about 4.7 GB): `ollama pull qwen2.5:7b`. A graphics card with
8 GB makes reading much faster; without one an invoice can take minutes. In PowerShell, from this folder:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

This also installs PaddleOCR (about 1 GB). Add `-SkipOcr` to leave it out; scans then need
[Tesseract](https://github.com/UB-Mannheim/tesseract/wiki). On macOS or Linux: `make setup`.

## Run

```powershell
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
```

Open <http://localhost:3000> and create the admin account. On macOS or Linux run `make dev-backend` and
`make dev-frontend` in two terminals.

To try it, create a batch in USD and upload the invented documents from [sample-data/](sample-data/).
The spreadsheet asks you to confirm its columns, because it does not say which sign means money going out.

Run all checks with `scripts\check.ps1` (add `-E2E` for browser tests), or `make lint test e2e`.

Everything you upload stays in `data/`, which Git ignores. Files are not encrypted by the app, so turn on
disk encryption such as BitLocker.

## Use from a phone

Start with `scripts\dev.ps1 -Lan` and follow [docs/phone-access.md](docs/phone-access.md). Use a trusted
network only.

## AI evaluation results

Measured on 2026-12-22 with `qwen2.5:7b` (prompts `invoice_v3`, `receipt_v2`), PaddleOCR, on an AMD Ryzen 7 5800X3D
with 16 GB RAM and an NVIDIA RTX 3070 Ti, Windows 11, code version `967eb09`. Dataset: the synthetic
[v1](evaluation/dataset/v1/README.md) set of 122 documents (100 invoices, of which 30 are scans and 10 are duplicates; a
bank statement; a transaction listing; 20 receipts). Processing took 18 minutes. Full report:
[evaluation/results/20261222-122301-qwen2.5-7b.md](evaluation/results/20261222-122301-qwen2.5-7b.md).

| Measurement | Result |
|---|---|
| Invoice number accuracy | 99 % (99 of 100) |
| Total amount accuracy | 100 % (100 of 100) |
| Invoice date accuracy | 100 % (100 of 100) |
| Supplier name accuracy | 99 % (99 of 100) |
| Duplicate detection | precision 100 % (9 of 9 flagged pairs), recall 90 % (9 of 10 true pairs) |
| Transaction matching accuracy | 86 % of invoices (86 of 100); automatic matches 100 % correct (18 of 18) |
| Documents needing human review | 1.6 % (2 of 122) |

How to read them:

- **The documents are synthetic, so these results may not transfer to real documents.** Real layouts, scan quality and
  wording vary far more.
- The figures are the application's values before any human correction (the model plus the app's own checks against the
  document text), not the model alone.
- Of the 14 matching errors, 11 are a payment suggested for the exact copy of an invoice instead of the original; the two
  cannot be told apart, so both count as wrong. 20 of the 100 invoices are right because nothing was predicted for an
  invoice that has no payment. Only 18 matches were automatic; the rest were suggestions for a person.
- The two wrong values (an `O` read as `0` in a scanned invoice number, and a customer name taken for the supplier) were
  **not** sent to review: confidence scoring did not catch them.
- Ten duplicate pairs are few: one pair more or less moves recall by 10 points. The missed pair is an invoice re-issued
  under a new number and date.

Method and definitions: [evaluation/README.md](evaluation/README.md).

## Known limitations

- The PDF report cannot show Chinese, Japanese or Korean text (shown as □; the Excel report has it).
- A payment that is a little short leaves the invoice partly paid; there is no write-off.
- Matches by hand between different currencies are not supported.
- English documents with a decimal point only; one invoice per file.
- Traffic on the local network is unencrypted HTTP.
- The Docker files have not been tested yet.

## Licence

[MIT](LICENSE)
