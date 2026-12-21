# DocuMatch AI — AI Document Intelligence & Reconciliation

An end-to-end AI-powered document extraction and financial reconciliation platform with human-in-the-loop validation.

> **Status: Phase 1 of 5 (Foundation).** You can create accounts, organise work into batches, and upload and
> view documents. AI extraction, matching, exceptions and reports are **not built yet**.
> See [docs/development-progress.md](docs/development-progress.md).

## What problem does it solve?

Checking invoices against bank statements and receipts by hand is slow, and duplicates, wrong amounts and
missing documents are easy to overlook. DocuMatch AI is being built to do the reading and comparing, and to
leave uncertain cases to a person.

## What makes it an AI application?

A language model running on your own computer will read each document and extract its details (Phase 2).
It never decides whether something is paid: fixed rules or a person do that.

## Architecture

See [docs/architecture.md](docs/architecture.md) for diagrams and
[docs/technical-design.md](docs/technical-design.md) for decisions.

```
Laptop or phone browser → Frontend :3000 → Backend 127.0.0.1:8000 → SQLite and file store
                                                                  → Ollama (from Phase 2)
```

## Features available now

- First-run setup, login, and three roles: admin, reviewer, viewer
- Batches with a currency and an optional period; closed batches are read-only
- PDF, PNG, JPG, XLSX and CSV upload with content checks and duplicate detection
- Tamper-evident log of every change
- Layouts for desktop and phone

## Technologies

React, TypeScript, Vite, Tailwind CSS · Python, FastAPI, SQLAlchemy, Alembic, SQLite · Pytest, Vitest, Playwright

## Install (Windows 10/11)

You need [Python 3.11+](https://www.python.org/downloads/) and [Node.js 22.22+ or 24.15+](https://nodejs.org/). In PowerShell, from this folder:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

On macOS or Linux: `make setup`.

## Run

```powershell
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
```

Open <http://localhost:3000> and create the admin account. On macOS or Linux run `make dev-backend` and
`make dev-frontend` in two terminals.

Run all checks with `scripts\check.ps1` (add `-E2E` for browser tests), or `make lint test e2e`.

Everything you upload stays in `data/`, which Git ignores. Files are not encrypted by the app, so turn on
disk encryption such as BitLocker.

## Use from a phone

Start with `scripts\dev.ps1 -Lan` and follow [docs/phone-access.md](docs/phone-access.md). Use a trusted
network only.

## AI evaluation results

None yet. Results will be published only after the real evaluation run in Phase 4.

## Known limitations

- Uploaded documents are stored but not processed yet.
- Traffic on the local network is unencrypted HTTP.
- The Docker files have not been tested yet.

## Licence

[MIT](LICENSE)
