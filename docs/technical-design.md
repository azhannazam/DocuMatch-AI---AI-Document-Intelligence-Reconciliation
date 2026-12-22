# Technical design decisions

Records decisions, assumptions and every deviation from `Project_1_Technical_Specification.md` ("the spec").

## Development environment (checked 2026-12-21)

| Item | Found | Consequence |
|---|---|---|
| OS | Windows 11 Pro, 16 GB RAM, NVIDIA RTX 3070 Ti | Meets the 16 GB recommendation for a 7B model (Q8) |
| Python | 3.11, 3.12, 3.13 | The virtual environment uses 3.11: the spec's minimum, and the safest choice for PaddleOCR in Phase 2 |
| Node / npm | 24 / 11 | Fine; 22.22 or later is required and CI uses 22 |
| Git | 2.50 | Fine |
| Tesseract | 5.5.0 | Phase 2 fallback OCR engine is available |
| Docker | Missing | Docker files cannot be tested here. Install: `winget install Docker.DockerDesktop` |
| Ollama | 0.40.25, running, with `qwen2.5:7b` already downloaded; not on PATH | Ready for Phase 2 |
| GitHub CLI | Installed in `C:\Program Files\GitHub CLI`; not on PATH | Open a new terminal or call it by full path |
| Project path | Contains spaces and `&` | See D1 |

## Decisions

**D1 – npm scripts call tools through `node`.** npm's Windows command shims break when the path contains
`&`, as this folder's does (`'Reconciliation' is not recognized…`). Scripts therefore use
`node node_modules/vite/bin/vite.js` and similar. This works on every OS. `npx` stays unusable in this folder.

**D2 – Uploaded documents stay `UPLOADED` with no job.** The spec's upload example returns `QUEUED` and a job
id, but Phase 1 is storage and listing only. Creating jobs that nothing processes would show false progress.
*Superseded in Phase 2:* uploads are now queued at once.

**D3 – Unreadable PDFs are rejected at upload.** Counting pages requires opening the PDF, so corrupt and
password-protected files are found immediately and rejected with `CORRUPT_FILE` (in the spec's 400 list).
Spec row E2 instead describes a `FAILED` document plus an exception; since Phase 2 that
happens to files that open but fail later. The exception list itself is Phase 3.

**D4 – The audit writer is built now, not in Phase 4.** `audit_log` requires hashes from the first row and
spec 9.1 requires an entry in the same transaction as each change. Adding it later would leave a gap in the
history. The audit page and verification endpoint remain in Phase 4.

**D5 – Writes begin with `BEGIN IMMEDIATE`.** The audit chain reads the last hash and then appends. Taking the
SQLite write lock first prevents two requests from extending the same entry, and makes first-run setup and
duplicate checks race-free.

**D6 – Sessions are signed cookies with no server-side table.** Each request reloads the user, so deactivation
and role changes apply at once. The token includes a fingerprint of the password hash, so a password change
ends existing sessions. Limitation: logout clears the browser's cookie but cannot revoke a stolen copy, which
stays valid until it expires. For the same reason, reactivating a user also revives a session that
has not yet expired; reset the password as well to end it.

**D7 – Login lockout is held in memory.** The backend is a single process. A restart clears the counters,
and an admin password reset releases that user. Known trade-off of a per-username lockout: someone on the network
can keep a known username locked out by failing on purpose. Existing sessions are unaffected.

**D8 – Extra error codes.** `INVALID_CREDENTIALS`, `SETUP_ALREADY_COMPLETE`, `USERNAME_TAKEN` and
`TOO_MANY_FILES` were added so the interface can explain these cases. Request-schema failures return 400
`VALIDATION_ERROR` as the spec lists, not FastAPI's default 422.

**D9 – User management is included in Phase 1.** The roadmap names roles but not the `/users` endpoints. Without
them nobody but the first admin could exist and roles could not be used. The last active admin cannot be
removed.

**D10 – E2E tests have their own `package.json`** in `tests/e2e`, because Node resolves packages from the test
file's own folder and the spec places those tests outside `frontend/`.

**D11 – `degraded` health status.** The spec shows only `ok`. `degraded` means the app works but Ollama or the
model is missing (the amber status dot in spec 8.1).

**D12 – Upload edge cases.** One request may carry at most 20 × `MAX_UPLOAD_MB`; JSON bodies are capped at 1 MB.
Images are limited to 100 megapixels and workbooks to 200 MB unpacked (decompression bombs). A file the server
cannot store is listed in `rejected` as `INTERNAL_ERROR`, so files already accepted are still reported.

**D13 – Batch and document ids are never reused.** SQLite may hand out the highest id again after a delete, which
would let a new batch inherit a deleted one's audit history. The application assigns these ids; the schema is
unchanged.

**D14 – Session renewal is limited to once every 5 minutes**, so a request in flight during logout is unlikely to
restore the session. Idle expiry can come up to 5 minutes early. An admin who changes their own password stays
logged in; their other sessions end.

**D15 – The backend migrates its database at startup.** This is a local app with one process, so a separate
manual step would only be something to forget. A failed migration rolls back.

**D16 – API documentation assets are bundled** in `backend/app/static/swagger-ui`, not loaded from a CDN, so nothing
is fetched at runtime (NFR-2).

**D17 – Tailwind CSS 4** is configured in `frontend/src/styles/index.css`, so the spec's `tailwind.config.ts` does not
exist.

## Phase 2 decisions

**D18 – PaddleOCR runs without oneDNN.** PaddlePaddle 3.3.1's CPU acceleration fails on Windows with
`NotImplementedError (onednn_instruction.cc)`. The mobile PP-OCRv5 models are used. PaddleOCR is an optional install
(`pip install -e ".[ocr]"`) because it adds about 900 MB; Tesseract is the fallback. On a skewed test page PaddleOCR read
every line correctly except one missing space, and Tesseract misread a house number.

**D19 – Models are downloaded only by `scripts/download_models.py`.** At runtime OCR loads local files and never
contacts a model host (NFR-2).

**D20 – No OpenCV.** Deskewing and noise removal use Pillow and NumPy. The spec suggests OpenCV, but PaddleOCR
installs its own OpenCV build and two builds overwrite each other's files.

**D21 – Uploads are allowed while a batch is processing.** The spec requires `OPEN`, but also makes a batch
`PROCESSING` while it has jobs, so the first of several files would block the others.

**D22 – Every running job is requeued at startup**, not only those older than 10 minutes. One process runs all jobs, so
anything still marked running was interrupted. A job is tried four times so that all three waits (5, 30 and 120 s)
are used, and a file that crashes the application three times is given up.

**D23 – Three columns were added to the spec's tables:** `documents.version` (two people editing, E17),
`documents.issues_json` (what a reviewer should look at) and `batches.date_order` (how to read 03/04/2026, E13).

**D24 – Boxes are stored as fractions of the page**, not pixels, so they fit any zoom level.

**D25 – Review rule until Phase 3.** Confidence scores are Phase 3. Until then a document needs review when a critical
field is empty or is not found in the document's text, or when something does not add up.

**D26 – Values are checked, not trusted.** The model must quote the text it used. Dates are read again from that text,
amounts must match a strict format, and each value is looked up on the page. In a first test the model answered
`go.1080.00 USD` for a total of 1080.00.

**D27 – Processing again replaces corrections.** The interface warns first, and the corrected values stay in the audit
log.

**D28 – The straightened page is stored, and boxes refer to it.** The spec rotates the boxes back onto the original scan,
but on skewed statements that mixed up neighbouring lines. The original file is still available for download.

**D29 – A value that is not found in the document is kept only if it is essential.** Essential values are shown as not
found and send the document to review. Optional ones are dropped, with a note. A value recovered from a printed label
instead of the model also carries a note.

**D30 – Tests with the real models are separate.** `pytest -m llm` needs Ollama and PaddleOCR. The normal suite replays
recorded answers, so it runs anywhere, including CI.

**D31 – Data can be entered by hand** (`POST /documents/{id}/manual`) for documents that could not be read, so work goes on
while Ollama is down (NFR-7). Statement rows can be added and deleted, because an unreadable row could otherwise never be
completed. Both are additions to the spec's API and are recorded in the audit log.

**D32 – Printed currencies are kept.** If an invoice, a receipt or a transaction is not in the batch's currency, the
document needs review. The mixed-currency
exception itself (E14) is Phase 3.

**D33 – A value is accepted only if the document confirms it.** Independent testing showed that looking for contradictions
is not enough. A total must stand at a label that says so, or follow from the printed subtotal and tax. Whether a payment
goes in or out must follow from its column, a CR or DR mark, or the balances. Otherwise the document goes to review, or the
app asks. One exception: when every amount in a list is negative, they are read as money going out.

**Known minor limits, accepted for now:** amounts with a decimal comma (1.234,56) are refused and sent to review (Q7);
long documents are cut to their first and last pages, with a note; an open live-update connection can outlast a session
by up to 15 seconds, and a stolen cookie keeps working after logout (see D6); name search ignores case only for A–Z (SQLite's `lower()`); an invalid
`Range` header on a file download returns a plain error instead of the JSON envelope; after a document is deleted,
keyboard focus returns to the start of the page.

**Known limit of the audit chain:** it detects changed or removed entries, except removal of the newest ones. That
needs a copy of the latest hash kept elsewhere; to be decided in Phase 4.

## Phase 3 decisions

The agreement between the parts is [phase-3-contract.md](phase-3-contract.md).

**D34 – Doubt makes a suggestion.** A wrong automatic match is the worst error the app can make; a missed one costs a click.
Beyond the spec's gates, score and margin, a match is automatic only if no other invoice fits the same payment about as well
(the spec looks only at the invoice's other payments), both documents are checked, it is one payment for one invoice, and the
description names neither another supplier nor another invoice. Ambiguity is judged before any payment is assigned. A
reviewer sees each of these conditions next to the four gates.

**D35 – Identifiers must stand on their own.** An invoice number counts only when it is not part of a longer number or word.
Numbers of only digits must keep their digit groups, never count as dates, account, card or order numbers, and if shorter
than six digits only after "invoice", "inv", "bill" or "#". Independent testing showed that the spec's substring rule let a
date or an account number decide an automatic match.

**D36 – Names.** RapidFuzz's `token_set_ratio` gives 100 when one name is part of the other, so "Acme" would equal "ACME
LOGISTICS". Such a name scores at most 75, and payment services in front of a name (PayPal, Wise) are skipped.
The letters of a reference joined to its number ("BRAVO TOOLS BT-77702") are not more of a name, unless the supplier's
own name has digits ("3M"); so a short company code joined to a number ("ACME HK-123"), or another supplier of the batch
whose name has digits ("Acme 2GO"), is not seen as a longer name either. An automatic match still needs the invoice
number in the payment text and an equal amount.
Known limit: only words *after* the name are capped. "GLOBAL ACME TRADING" still scores 100 against "Acme Trading"; when
the other company is not in the batch and the invoice number and amount also agree, the match can be automatic. If the
longer name is a supplier in the batch, the match is only suggested.

**D37 – The model's reading of a bank description helps to find candidates, never to automate.** Whether a match is
automatic is judged on the score without it (principle 1). Its explanation of a suggestion is shown, labelled as AI.

**D38 – At most 100 payments are compared with one invoice**, and payments far off in amount that name nothing are left out.
When more fit, none of them becomes automatic. This keeps matching of 200 invoices against 5,000 payments near one second.

**D39 – Decisions are kept; system results are worked out again.** A matching run compares its result with what is stored:
an unchanged match keeps its row and id, the rest is removed or created, and the audit log records only differences.
Approved and rejected matches are inputs. A stored plan is used only if nothing changed while it was computed.

**D40 – Matched documents are protected.** A record in an approved match cannot be corrected, processed again or deleted;
the reviewer unmatches first. Automatic and suggested matches of a changed record are removed and the batch is marked out of
date. Processing a document again therefore also forgets rejections of its records; the audit log keeps them.

**D41 – Exceptions keep their decision until the facts change.** An exception is identified across runs by a key built from
document ids, which are never reused. A decided exception opens again only when its evidence changes, such as a corrected
amount; one that no longer applies is resolved by the system.

**D42 – Several payments or invoices are only suggested.** Payments that name the same invoice form one group; a payment
covering several invoices of one supplier is found by a bounded search (spec 9.6.5).

**D43 – A short payment stays partly paid.** A reviewer can approve 729.00 against an invoice of 744.00 with a reason, but the
invoice shows 15.00 still open, as spec 9.6.7 defines. There is no "write off the difference" in v1.

**D44 – Manual matches stay in one currency** and are one-to-one, one-to-many or many-to-one. Amounts are never converted
(Q3), so a cross-currency match could not show what is paid.

**D45 – A listing line missing from the bank statement can only be suggested** when a statement covers its date: the
listing may record a payment that never left the bank (Q2, Q4).

**D46 – Uploads are allowed until a batch is closed**, also when it is ready for review. Results are then marked out of
date until matching runs again. Closing a batch with open exceptions needs a confirmation, which is audited.

**D47 – Confidence** follows spec 9.4.5 and adds to the Phase 2 review rule: a document needs review when either says so.
Documents read before Phase 3 have no confidence until they are processed again. On the synthetic demo set (run of
2026-12-22, `scripts/try_sample_data.py`) all 197 values were correct, and their confidence ranged from 0.90 to 1.00, so
none fell below the 0.80 review threshold. That set says nothing about how confidence behaves on wrong values.

**D48 – No embedding model for near-duplicates.** DUP-4 uses character 5-gram Jaccard similarity, which the spec allows;
sentence-transformers would add a large download for little gain. Two recurring invoices with different numbers and
different dates or totals are not reported as near-duplicates.

## Phase 4 decisions

The shared plan is [phase-4-contract.md](phase-4-contract.md).

**D49 – Evaluation charts without a chart library.** The spec suggests Recharts. The dashboard draws plain CSS bars
with every value written as text, plus a table with the same figures. This adds no dependency, and the figures stay
readable by screen readers and at 390 px.

**D50 – Exports and evaluations have their own threads.** An export runs on one export thread and an evaluation on
one evaluation thread; the document workers take neither. An export therefore never waits behind a queue of documents,
does not make the batch "processing", does not block matching, closing or deleting, and works on a closed batch (it
changes no business data). Files are written to a temporary name and renamed when complete. They are removed with the
batch and can be made again; nothing restores them.

**D51 – The evaluation runs in a temporary workspace** with its own database and files, built from the same services
as the app, and deleted afterwards. It never reads or changes the user's batches. Column mappings of listings are
confirmed as suggested, the only step a person would otherwise take, and the result says so. Metrics use the values
the application produced before any human correction: the model's answers after the application's checks against the
document text (for example the amount printed on the "Total" line). They measure the whole system, not the model
alone. A run that was interrupted by a restart is marked failed, not repeated.

**D52 – Documents that need a column mapping count as needing review** in the evaluation's human-review figure,
together with `NEEDS_REVIEW` and `FAILED` (spec 13.6 names only those two). A person has to act on them.

**D53 – A version conflict returns no fresh data.** Spec E17 asks that a 409 after a concurrent edit include the
current data. The answer says what happened, and the page reloads the record itself. The result for the user is the
same, and the error format stays the same for every endpoint.

**D54 – A negative total without a credit-note title stays an invoice** sent to review with the message "credit note
or refund" (spec E15 says `UNKNOWN`). Totals are stored without a sign (Phase 2 contract), so the reviewer decides.

**D55 – A partly read document is capped at confidence 0.7** (spec E11), also after a timeout, when the model saw only
the first two pages.

**D56 – Export details.** Times in the Excel file are UTC and labelled so. Text is limited to Excel's 32,000
characters per cell, and characters that Excel cannot store are removed. The PDF embeds DejaVu Sans (bundled in
`backend/app/static/fonts/` with its licence), which covers Latin with accents, Greek and Cyrillic. Characters it cannot
draw, such as Chinese or Japanese, are shown as "□" and the PDF says so under its title; the Excel export keeps the
full text. Characters beyond the Basic Multilingual Plane, such as emoji, display correctly but copy out of the PDF as
another character, a limit of the PDF library. The PDF shows statuses in words and a currency column; the Excel file keeps the API's values in their own
columns, so that they can be filtered.

**D57 – Extraction entries in the audit log name the result, not every value.** `EXTRACTION_COMPLETED` records the
document type, status, model and prompt; the values themselves are kept with the extraction run (raw answer and
per-field AI value). Every later change to a value is audited with its before and after value.

**D58 – The dataset is reproducible per platform.** The generator writes byte-identical files on every run, but the
compression libraries of Linux write other bytes for the same content, so the committed set (made on Windows) is
identified by the SHA-256 values in `manifest.json`, not by regenerating it. Tests check run-to-run identity everywhere
and identity with the committed files on Windows.

## Phase 5 decisions

The shared plan is [phase-5-contract.md](phase-5-contract.md).

**D59 – Docker data in a named volume.** Spec 15.3 mounts `./data` into the backend container. Compose instead keeps the
data in the named volume `documatch-data` (changeable with `DATA_VOLUME`). SQLite in WAL mode over the Docker Desktop
file share worked in a stress test (4 writer and 2 reader processes, 6,000 rows, integrity check clean) but took 15.8 s
against 0.2 s on a named volume. A volume also keeps container data apart from a native installation's `data/`.
[installation.md](installation.md) shows how to back the volume up and how to use a bind mount on Linux instead.

**D60 – Backend image layout.** The dependencies are installed from `pyproject.toml`; the code itself is not
installed but run from `/app/backend` through `PYTHONPATH`, so the repository root is `/app` as `app/config.py`
expects (it finds `evaluation/dataset` and `sample-data` there). The working directory is `/app`, so the spec's
`docker compose exec backend python scripts/seed_demo.py` works as written. The container runs as user 1000 and starts
uvicorn directly; the application migrates the database on startup. `FORWARDED_ALLOW_IPS=*` is safe because the API
port is not published and only the frontend container reaches it.

**D61 – OCR models inside the image.** PaddleOCR and its models are installed at build time (models in `/opt/paddlex`,
outside the data volume), so a container reads scans without the internet; this was checked with `--network none`.
The build argument `WITH_PADDLEOCR=0` gives a Tesseract-only image of 773 MB instead of 2.59 GB. Most of the size is the
`paddle` package (721 MB) and the full OpenCV with its graphics libraries, which PaddleX requires (the headless
OpenCV fails its dependency check).

**D62 – Compose settings.** The project is named `documatch`. The backend's Ollama address comes from
`DOCKER_OLLAMA_BASE_URL` (default `http://host.docker.internal:11434`), not from `OLLAMA_BASE_URL`, because the same
`.env` serves the native run, where `localhost` is right. The optional `ollama` profile runs `ollama/ollama:0.40.25`
with the volume `documatch-ollama`; the user then sets `DOCKER_OLLAMA_BASE_URL=http://ollama:11434`.

**D63 – Nginx.** `nginx:1.29-alpine` resolves `backend` through Docker's DNS on each request, so a recreated backend
is still found; uploads stream through to the API, which enforces the size limit; the event stream is unbuffered;
`index.html` is never cached and the hashed files in `/assets` are cached for a long time, so an update shows at once. A missing
file under `/assets` is a 404, not the app page. When the backend is stopped or starting, `/api` answers 503 with the
API's JSON error shape (code `SERVICE_UNAVAILABLE`, which only Nginx sends) instead of an HTML page.

**D64 – CI image build and secret scan.** A `docker` job builds both images with Buildx and the GitHub Actions cache,
starts them with Compose and checks the health answer through the frontend (`db: ok`, both OCR engines present; Ollama
is absent in CI, so it is not checked), the app page and a deep link. The secret scan runs the gitleaks container
(`v8.30.1`, pinned by digest) over the full history instead of `gitleaks-action`, which runs on the deprecated
Node 20.

**D65 – `HF_HUB_OFFLINE` has no effect.** The spec lists it for offline use with Hugging Face embeddings, which are
optional (A2) and not used: supplier similarity uses RapidFuzz alone. The setting stays in `.env.example` and the
Docker image sets it, so nothing would download if such a model were added later.

**D66 – Code layout.** The spec's example tree (section 14) is a suggestion; the code differs where a flatter layout
was clearer. The engines are single modules (`engines/matching.py`, `duplicates.py`, `suspicious.py`, `validation.py`,
`twins.py`) instead of `matching/` and `validation/` folders. The job worker is `services/worker.py` with
`services/job_queue.py`, not `app/jobs/`. The evaluation metrics and runner are in `backend/app/evaluation/`, so the
app's Evaluation page and `evaluation/run_eval.py` share them; the invoice templates are written in code in
`evaluation/generate_dataset.py`, so there is no `evaluation/templates/`. [architecture.md](architecture.md) shows the
actual layout.

## Deferred items

| Item | Phase | Reason |
|---|---|---|
| macOS and Linux installation, and the `ollama` Compose profile, not run | after v1.0 | Only Windows 11 was available; the instructions follow Docker's and Ollama's documentation |

## Assumptions and open questions

Spec section 18 defaults are in force until the project owner says otherwise.

| ID | Default in use | Affects |
|---|---|---|
| Q1 | Accounts payable only: bank debits against supplier invoices | **Now** |
| Q2 | The Excel listing is a second view of the same payments | Phases 2–3 |
| Q3 | One currency per batch, fixed at creation, never converted | **Now**: currency cannot be edited |
| Q4 | A receipt alone does not prove payment | **Now** |
| Q5, Q6 | Credit notes and multi-invoice PDFs go to review | **Now** |
| Q7 | English, decimal point | **Now** |
| Q8 | 16 GB RAM, no GPU. *This machine has a GPU, so extraction may be faster; to be measured* | Phase 2 |
| Q9 | Several users, three roles | **Now** |
| Q10, Q12 | Zero tolerance; auto-matches need no click (both are settings) | **Now** |
| Q11 | The seven rules in spec 9.8, each can be switched off | **Now** |
| Q13 | MIT licence | **Now**. Confirm the copyright name in `LICENSE` |
