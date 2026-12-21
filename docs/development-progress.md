# Development progress

Updated 2026-12-22. Phases follow section 16 of the specification.

| Phase | Milestone | State |
|---|---|---|
| 1 Foundation | M1 | **Complete** |
| 2 AI integration | M2 | **Complete** |
| 3 Intelligent processing | M3 | Not started |
| 4 Engineering quality | M4 | Not started |
| 5 Deployment and documentation | M5 | Not started |

# Phase 1

## M1 checklist

| Check | Result | Evidence |
|---|---|---|
| Start the application locally | Pass | `scripts/dev.ps1` |
| Use it from a desktop browser | Pass | Browser tests, Chromium at 1440 × 900 |
| Use it from a phone on the same network | Pass | Project owner logged in, created a batch, uploaded a file and saw it listed on a real phone, 2026-12-21 |
| First-run setup, login, create batch, upload, list | Pass | Browser tests on both layouts |
| Health check | Pass | `/api/v1/health` |
| Migrations | Pass | Upgrade, downgrade, and comparison with the specification's tables |
| Authentication and authorisation | Pass | Automated role matrix, repeated by hand in QA |
| Layouts at 390 px and 1440 px | Pass | Automated overflow checks and visual review; QA also covered 360, 768 and 1024 px |
| Automated tests | Pass | See below |
| GitHub Actions CI green | Pass | All five jobs, on Linux with Python 3.11 and 3.13. The first run failed on a type-check that behaves differently on Linux; fixed |

## Phase 1 tasks

Done: repository structure, licence, configuration, CI workflow; application factory, settings, error handling,
health check; SQLite with migrations for the six Phase 1 tables; setup, login, roles and user management; application
shell, login, batch and user pages; upload with content checks, storage and listing; audit writer; Windows scripts;
architecture and design documents.

Not part of Phase 1: everything listed under "Deferred items" in [technical-design.md](technical-design.md).

## Test results

Run on Windows 11, 2026-12-21.

| Suite | Result |
|---|---|
| Backend (Pytest, Python 3.11) | 270 passed, 99% line and branch coverage |
| Frontend (Vitest) | 80 passed |
| Browser (Playwright, Chromium, desktop and phone size) | 9 passed |
| Ruff, mypy, ESLint, Prettier, TypeScript, production build | No errors |

## Independent QA of Phase 1

A tester who did not write the code attacked the API, used the interface in every role and ran an accessibility scan.
Verdict: go, once one broken link was fixed. No blocker or high-severity defects.

| Finding | Severity | State |
|---|---|---|
| Links to this file were broken | Medium | Fixed |
| A password reset did not release a locked-out user | Medium | Fixed, tested |
| The upload page ignored `MAX_UPLOAD_MB` | Medium | Fixed, tested |
| Long batch names made the upload page scroll sideways | Medium | Fixed, tested |
| Wrong text when resetting your own password | Low | Fixed |
| One user's lockout disabled login for others on the same device | Low | Fixed, tested |
| Names with no-break spaces or joiners were rejected | Low | Fixed, tested |
| Development server sent no security headers | Low | Fixed |
| Node.js version differed between files | Low | Fixed |
| Very fast double click on a confirmation showed a false error | Low | Fixed, tested |
| Long usernames pushed table actions out of view | Low | Fixed |
| Reactivating a user revives an unexpired session | Low | Accepted, see D6 |
| Invalid `Range` header, non-ASCII search case, focus after deleting | Low | Accepted, listed in technical-design.md |

# Phase 2

## M2 checklist

"The sample-data set is processed end to end into invoices, receipts and bank transactions, with schema-valid JSON and
editable fields."

| Check | Result | Evidence |
|---|---|---|
| Sample set processed by the real app and model | Pass | `scripts/try_sample_data.py`: 27 of 27 documents, every compared value equal to `expected.json` |
| Schema-valid JSON | Pass | Invalid answers are refused and asked again, at most three times; tested with broken answers |
| Editable fields | Pass | Correction, verification, adding and deleting statement rows, entering a document by hand |
| Works without the model | Pass | Jobs wait and retry; everything else keeps working; data can be entered by hand |
| Upgrade of a Phase 1 database | Pass | Tried on a copy of real data |
| Clean installation | Pass | `scripts/setup.ps1` in a fresh copy, including the download of the OCR models |

The sample set is synthetic and was used during development, so this is a working check and **not an accuracy figure**.
Accuracy is measured in Phase 4. One run took 131 s with an RTX 3070 Ti that another program was also using.

## Test results

Run on Windows 11, 2026-12-22.

| Suite | Result |
|---|---|
| Backend (Pytest) | 1,005 passed, 97% line and branch coverage. Phase 2 was also run on Python 3.13 before the QA fixes; CI repeats it |
| Tests with the real models (`pytest -m llm`) | 3 passed |
| Frontend (Vitest) | 201 passed |
| Browser (Playwright, Chromium, desktop and phone size) | 15 passed |
| Ruff, mypy, ESLint, Prettier, TypeScript, production build | No errors |

## Independent QA of Phase 2

A tester who did not write the code tested four times, each time with new variations. The first three verdicts were no-go;
the third because of a single finding. The last verdict was go.

| Finding | Severity | State |
|---|---|---|
| Payments whose text mentions a balance or total were dropped | High | Fixed |
| A wrong invoice total could be accepted | High | Fixed: a total needs confirmation by the document (D33) |
| Transactions in another currency were stored in the batch's | High | Fixed: kept as printed and flagged |
| Reversals, and lists with a single signed amount column, could get the wrong direction | High | Fixed: needs confirmation, otherwise the app asks |
| Documents that failed could not be entered by hand | High | Fixed: new function |
| A bill that includes an earlier unpaid balance was accepted with that balance | High | Fixed |
| Statements with unreadable rows could not be completed | Medium | Fixed: rows can be added and deleted |
| Warnings stayed after the values were corrected | Medium | Fixed |
| Waiting for Ollama counted as a crash of the application | Medium | Fixed |
| Live updates did not resume after the backend crashed | Medium | Fixed |
| Wrong invoice number when labels stand above values | Medium | Fixed |
| Receipts with a tip added after the total | Medium | Fixed |

## Known limits

- A card statement with one signed amount column, whose balance is the amount owed, is read as a bank account if nothing in
  the file says it is a card: every direction is then reversed, without a warning.
- An amount due now that is only a deposit is not pointed out; the full invoice total is used.
- US statements split into "Deposits" and "Withdrawals" sections import no rows; Wise exports always need review.
- A receipt whose tip is labelled only "Service" can keep the amount before the tip, if the model picks that amount.
- A customer name without a "Bill to" label can be taken for the supplier if the model makes that mistake.
- The layouts of real banks were rebuilt from memory. Try your own statements and check the result.

# Open points

- Docker is not installed on the development machine, so the Docker files are untested (Phase 5).
- Not tested: Safari, Firefox, a real phone camera, a screen reader.
