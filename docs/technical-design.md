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
Phase 2 will queue new uploads and pick up documents still in `UPLOADED`.

**D3 – Unreadable PDFs are rejected at upload.** Counting pages requires opening the PDF, so corrupt and
password-protected files are found immediately and rejected with `CORRUPT_FILE` (in the spec's 400 list).
Spec row E2 instead describes a `FAILED` document plus an exception; that path will still exist in Phase 2 for
files that open but fail later.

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

**Known minor limits, accepted for now:** name search ignores case only for A–Z (SQLite's `lower()`); an invalid
`Range` header on a file download returns a plain error instead of the JSON envelope; after a document is deleted,
keyboard focus returns to the start of the page.

**Known limit of the audit chain:** it detects changed or removed entries, except removal of the newest ones. That
needs a copy of the latest hash kept elsewhere; to be decided in Phase 4.

## Deferred items

| Item | Phase | Reason |
|---|---|---|
| Job worker, SSE events, changing a document's type | 2 | Only meaningful with processing |
| `GET/PUT /settings` | 3 | Defaults are seeded now; nothing reads them until matching exists |
| Batch summary, open-exception counts | 3 | The tables do not exist yet. The UI does not show placeholder numbers |
| Optimistic locking (E17) | 2 | The spec's tables have no version column; to be added with field editing |
| Audit page, chain verification endpoint | 4 | Per the roadmap |
| Docker verification and CI image build | 5 | Docker files exist but are untested |

## Assumptions and open questions

Spec section 18 defaults are in force until the project owner says otherwise.

| ID | Default in use | Affects |
|---|---|---|
| Q1 | Accounts payable only: bank debits against supplier invoices | Phase 3 |
| Q2 | The Excel listing is a second view of the same payments | Phases 2–3 |
| Q3 | One currency per batch, fixed at creation, never converted | **Now**: currency cannot be edited |
| Q4 | A receipt alone does not prove payment | Phase 3 |
| Q5, Q6 | Credit notes and multi-invoice PDFs go to review | Phase 2 |
| Q7 | English, decimal point | Phase 2 |
| Q8 | 16 GB RAM, no GPU. *This machine has a GPU, so extraction may be faster; to be measured* | Phase 2 |
| Q9 | Several users, three roles | **Now** |
| Q10, Q12 | Zero tolerance; auto-matches need no click | Phase 3 |
| Q11 | The seven rules in spec 9.8 | Phase 3 |
| Q13 | MIT licence | **Now**. Confirm the copyright name in `LICENSE` |
