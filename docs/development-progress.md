# Development progress

Updated 2026-12-22. Phases follow section 16 of the specification.

| Phase | Milestone | State |
|---|---|---|
| 1 Foundation | M1 | **Complete** |
| 2 AI integration | M2 | **Complete** |
| 3 Intelligent processing | M3 | **Complete** |
| 4 Engineering quality | M4 | **Complete** |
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
Accuracy was measured in Phase 4. One run took 131 s with an RTX 3070 Ti that another program was also using.

## Test results

Run on Windows 11, 2026-12-22.

| Suite | Result |
|---|---|
| Backend (Pytest) | 1,005 passed on Python 3.11 and 3.13, 97% line and branch coverage |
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

# Phase 3

## M3 checklist

"The reference scenario produces auto-matches, suggestions and exceptions; a reviewer can approve and reject; no
reconciled status exists without gates passing or human approval."

| Check | Result | Evidence |
|---|---|---|
| Sample set produces auto-matches, suggestions and exceptions | Pass | `scripts/try_sample_data.py` with the real model: 8 automatic matches, 8 suggestions (one covering two invoices paid together), 10 exceptions; no wrong automatic match |
| A reviewer approves and rejects matches and exceptions | Pass | Browser tests on both layouts; integration tests for every decision |
| No reconciled status without passing gates or a person | Pass | A database check refuses an automatic match whose gates failed; only a person's decision creates `APPROVED`; tested, and attacked by the engines QA |
| Confidence scoring and review routing | Pass | Spec 9.4.5; on the sample set all 197 values were correct, with confidence from 0.90 to 1.00 |
| Receipts, statement and listing twins, duplicates, suspicious rules | Pass | Engine unit tests, property tests with Hypothesis, integration tests |
| One-to-many | Pass, suggestions only | D42 |
| Upgrade of a Phase 2 database | Pass | Migration 0003, upgrade and downgrade tested |
| GitHub Actions CI green | Pass | All jobs, on Linux with Python 3.11 and 3.13. The first run had one frontend test time out; it found a real focus race, fixed |

The sample set is synthetic and was used during development, so these are working checks and **not accuracy figures**.
Reading the 27 documents took 144 s and matching 3 s, on an RTX 3070 Ti that another program was also using. Matching a
batch of 200 invoices and 2,000 payments took 0.8 s through the API.

## Phase 3 tasks

Done: confidence scoring; matching engine (candidates, gates, score, decision, allocation, status derivation); receipts;
statement and listing twins; duplicate and suspicious-payment rules; validation and the exception lifecycle; the AI match
assistant (reading unclear descriptions, explaining close calls); reconciliation, match, exception and settings pages;
batch summary; matching by hand; approve, reject, unmatch and undo.

Moved to Phase 4: Excel and PDF export and the audit page (see Deferred items in [technical-design.md](technical-design.md)).

## Test results

Run on Windows 11, 2026-12-22.

| Suite | Result |
|---|---|
| Backend (Pytest, Python 3.11) | 1,358 passed, 96% line and branch coverage; engines 97% |
| Tests with the real models (`pytest -m llm`) | 4 passed |
| Frontend (Vitest) | 275 passed |
| Browser (Playwright, Chromium, desktop and phone size) | 25 passed |
| Ruff, mypy, ESLint, Prettier, TypeScript, production build | No errors |

## Independent QA of Phase 3

**Engines.** A tester who did not write the engines attacked them three times with hand-made cases and a fuzzer
(6,000 random batches). The first two verdicts were no-go; the third was go.

| Finding | Severity | State |
|---|---|---|
| Account, PO, card and date-like numbers could count as the invoice number and make a match automatic | High | Fixed (D35) |
| A short supplier name matched a longer company ("Acme" and "ACME LOGISTICS") | High | Fixed (D36) |
| Supplier payments with "fee" or "charge" in the text were treated as bank charges | Medium | Fixed |
| The name limit was skipped after words such as MOBILE or ONLINE | Medium | Fixed |
| An AI hint could make a match automatic | Medium | Fixed (D37) |
| Several payments naming the same invoice let one be matched automatically | Medium | Fixed |
| Suspicious rules counted suggestions as matched | Medium | Fixed |
| Large batches took 8 to 18 s | Medium | Fixed: under 1 s |
| Words in front of a supplier's name are not limited | Low | Accepted, D36 |
| At most 100 payments are compared with one invoice | Low | Accepted, D38 |

**Whole system.** A second tester used the running application through the browser (desktop and phone size) and the
API, in every role, with the fake and the real model. The first verdict was no-go because of two High findings. All
findings were fixed with regression tests; the second check, which also attacked the fixes, was go.

| Finding | Severity | State |
|---|---|---|
| Lowering the amount of a matched statement line failed with an internal error | High | Fixed, tested |
| Unmatch by two reviewers at once could take back a rejection, so matching paired the records again | High | Fixed: the page sends the status it showed, and a changed match is refused (409), tested |
| A payment text with the invoice number after the name ("BRAVO TOOLS BT-77702") was never matched automatically | Medium | Fixed (D36), tested |
| On a phone, a message covered buttons after deciding an exception | Low | Fixed: messages appear at the top on phones |
| Keyboard focus was lost after deciding an exception | Low | Fixed, tested |
| The same invoice and payment pair could be given twice in one match, or matched again by hand | Low | Fixed: refused, tested |
| The amount message was misleading when a person used only part of a payment | Low | Fixed, tested |
| "Invoices not fully paid" left out the suggested ones | Low | Fixed: the link now says "unmatched or partly paid"; suggested ones are under "to approve" |
| A longer supplier name with digits ("Acme 2GO") in the batch does not stop an automatic match to "Acme" | Low | Accepted: the payment must also quote Acme's invoice number and amount; D36 |

## Known limits

- A supplier name with extra words in front ("GLOBAL ACME TRADING" for "Acme Trading") can still match fully (D36).
- Words with digits after a name ("ACME 2GO", "ACME HK-123") are not seen as a longer name (D36).
- On a phone, a message covers the row of batch links at the top for a few seconds; it can be dismissed.
- A payment that is a little short leaves the invoice partly paid; there is no write-off (D43).
- Matches by hand use one currency (D44); exports and the audit page come in Phase 4.

# Phase 4

## M4 checklist

"CI green with coverage target met; first real evaluation run stored and visible; exports work."

| Check | Result | Evidence |
|---|---|---|
| Coverage target (80 %) | Pass | 96 % line and branch coverage of the backend; engines 97 % |
| Real evaluation run stored | Pass | Run of 2026-12-22 on commit `967eb09`: [evaluation/results/20261222-122301-qwen2.5-7b.md](../evaluation/results/20261222-122301-qwen2.5-7b.md) and `.json`, summarised in the README |
| Run visible on the Evaluation page | Pass | The owner started a run from the Evaluation page on 2026-12-22 (run #1, qwen2.5:7b, stored in the app's database). It gave the same figures as the command-line run: invoice number 99/100, total 100/100, date 100/100, supplier 99/100, duplicate precision 9/9, recall 9/10, matching 86/100, review 2/122 |
| Exports work | Pass | Excel and PDF downloaded in browser tests on both layouts; their figures equal the API and the dashboard (integration tests, and checked by QA) |
| Audit log page and chain check | Pass | Browser tests; tampering found in tests and by QA on database copies |
| Spec 13.2, 13.3, 13.5 and 11.1 covered | Pass | Every item has a named test: [test-coverage.md](test-coverage.md) |
| Upgrade of a Phase 3 database | Pass | Migration 0004, upgrade and downgrade tested |
| GitHub Actions CI green | Pass | All jobs, on Linux with Python 3.11 and 3.13 (run 51063048156). The first run failed two tests that compared regenerated files with the committed ones byte for byte; Linux compresses them differently (D58), fixed |

## Phase 4 tasks

Done: audit API and page (filters, before and after, chain check); Excel and PDF export; synthetic evaluation dataset
(100 invoices, statement, listing, receipts, ground truth) and its generator; evaluation runner, metrics, in-app runs and
`run_eval.py`; evaluation dashboard; tests for every item of spec 13.2, 13.3, 13.5 and 11.1, with edge-case fixtures;
error-handling pass over 11.1 (one fix: E11, D55).

## AI evaluation

Real run on 2026-12-22 with `qwen2.5:7b`, PaddleOCR, RTX 3070 Ti, 122 synthetic documents, 18 minutes. Invoice number
99 % (99/100), total 100 % (100/100), date 100 %, supplier 99 %; duplicates precision 100 % (9/9), recall 90 % (9/10);
matching 86 % of invoices (86/100), automatic matches 18 of 18 correct; review 2 of 122 documents; neither of the two
wrong values was sent to review. Synthetic documents: **these results may not transfer to real documents.** How to read
them is in the README and in [evaluation/README.md](../evaluation/README.md).

A trial run before the QA fixes, on an earlier version of the dataset, is not published.

## Test results

Run on Windows 11, 2026-12-22.

| Suite | Result |
|---|---|
| Backend (Pytest, Python 3.11) | 1,505 passed, 96 % line and branch coverage; engines 97 % |
| Tests with the real models (`pytest -m llm`) | 4 passed |
| Frontend (Vitest) | 323 passed |
| Browser (Playwright, Chromium, desktop and phone size) | 32 passed |
| Ruff, mypy, ESLint, Prettier, TypeScript, production build | No errors |

Two timing checks (the engine speed test and two frontend tests with a 5 s limit) fail when every suite runs at once on
this machine and pass when run alone; CI runs them alone.

## Independent QA of Phase 4

**Evaluation.** A reviewer who did not write the harness checked the dataset against the printed documents, recomputed
the metrics by hand on edge cases, and attacked the runner's isolation. First verdict go, with two High findings in the
dashboard; second verdict go.

| Finding | Severity | State |
|---|---|---|
| "What the AI got wrong" listed correct documents as errors | High | Fixed, tested |
| The metric filter of that list sent names the API refuses | High | Fixed; a test ties the page's names to the API's |
| Values measured are the app's, not the model's raw answers; docs said otherwise | Medium | Docs corrected (D51) |
| Every near-duplicate was a case the app's rules look for; no look-alikes | Medium | Dataset changed: 11 look-alike invoices, 2 duplicate kinds the rules are not built for |
| Payments given to a duplicate's copy make up much of the matching errors | Medium | Counted and shown next to the figure |
| Lines paired with the ground truth greedily | Low | Fixed: best assignment, tested |
| Reproducibility details missing (dataset fingerprint, settings, commit at start) | Low | Fixed |
| Other Lows (empty predictions, ties, copies, path tests) | Low | Explained in the results, tested |

**Whole system.** A second tester used the running application in every role at phone and desktop size, opened the
exported files, tampered with copies of the database and ran accessibility scans. Both verdicts go.

| Finding | Severity | State |
|---|---|---|
| PDF lost text outside Latin-1 (Ł, Cyrillic, Greek) | Medium | Fixed: bundled DejaVu Sans; Chinese, Japanese, Korean shown as □ with a note (D56) |
| Audit date filters used UTC days while times are shown in local time | Medium | Fixed, tested in several time zones |
| Verify said "nothing removed", but removing the newest entries cannot be detected | Low | Wording fixed; newest hash shown |
| PDF tiles counted differently from the dashboard; no currency column; raw status names | Low | Fixed |
| Phone "More" menu lacked arrow keys; accessibility details | Low | Fixed |
| Deleted batch linked to a missing page; dataset errors showed server paths; raw run details | Low | Fixed |
| A date at the edge of the calendar gave an internal error | Low | Fixed, tested |
| Extraction entries in the audit log do not list every value | Low | Accepted, D57 |
| Emoji copied out of a PDF come out as another character | Low | Accepted, D56 |

## Known limits

- Confidence scoring missed both wrong values in the evaluation; a misread value can look certain.
- Payments that cover several invoices are found only partly; most matches are suggestions, not automatic.
- An invoice re-issued under a new number and date is not reported as a duplicate.
- The PDF report cannot show Chinese, Japanese or Korean text; the Excel report can.
- The audit chain check cannot detect removal of the newest entries unless the newest hash was noted.

# Open points

- Docker Desktop is now installed on the development machine; the Docker files are tested in Phase 5.
- Not tested: Safari, Firefox, a real phone camera, a screen reader.
