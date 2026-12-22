# DocuMatch AI — AI Document Intelligence & Reconciliation

An end-to-end AI-powered document extraction and financial reconciliation platform with human-in-the-loop validation.

> **Status: Phase 3 of 5 (intelligent processing).** Upload invoices, receipts and bank statements; the app reads them,
> matches payments to invoices and lists what needs attention, and you decide. Excel and PDF reports and the audit page
> are **not built yet** (Phase 4).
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
- Tamper-evident log of every change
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

None yet. Results will be published only after the real evaluation run in Phase 4.

## Known limitations

- No reports to download yet; no page to browse the change log (Phase 4).
- A payment that is a little short leaves the invoice partly paid; there is no write-off.
- Matches by hand between different currencies are not supported.
- English documents with a decimal point only; one invoice per file.
- Traffic on the local network is unencrypted HTTP.
- The Docker files have not been tested yet.

## Licence

[MIT](LICENSE)
