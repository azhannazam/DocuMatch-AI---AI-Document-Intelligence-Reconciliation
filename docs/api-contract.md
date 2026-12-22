# Phase 1 API contract

The agreement between backend and frontend for everything implemented in Phase 1.
It narrows Section 7 of the specification to what exists today; later phases extend it.
Processing, review and records are in [phase-2-contract.md](phase-2-contract.md), which wins where the two differ.
Matching, exceptions, the batch summary and matching settings are in [phase-3-contract.md](phase-3-contract.md).
Interactive documentation is served by the backend at `/api/v1/docs`.

## Conventions

- Base path `/api/v1`, JSON unless stated.
- Session cookie `dm_session` (HttpOnly, SameSite=Lax, 12 h idle expiry, renewed by activity).
- Every POST/PATCH/PUT/DELETE needs the header `X-Requested-With: documatch`, including login and setup. Otherwise `403 CSRF_HEADER_MISSING`.
- Roles: `viewer` reads; `reviewer` also creates, edits, uploads, deletes documents and closes batches; `admin` also manages users and reopens or deletes batches.
- Lists: `?page=1&page_size=50` (max 200) → `{"items":[],"page":1,"page_size":50,"total":0}`.
- Timestamps `2026-01-15T08:30:00.000Z`; dates `YYYY-MM-DD`.
- Errors always look like this, and unknown body fields are rejected:

```json
{"error": {"code": "VALIDATION_ERROR", "message": "…", "details": [{"field": "currency", "issue": "…"}], "request_id": "b1f6c0e2"}}
```

| HTTP | Codes used in Phase 1 |
|---|---|
| 400 | `VALIDATION_ERROR` (including all request-schema failures), `UNSUPPORTED_FILE_TYPE`, `FILE_TOO_LARGE`, `TOO_MANY_PAGES`, `CORRUPT_FILE`, `TOO_MANY_FILES` |
| 401 | `NOT_AUTHENTICATED`, `INVALID_CREDENTIALS` |
| 403 | `FORBIDDEN`, `CSRF_HEADER_MISSING` |
| 404 | `NOT_FOUND` |
| 405 | `METHOD_NOT_ALLOWED` |
| 409 | `DUPLICATE_UPLOAD`, `BATCH_CLOSED`, `INVALID_STATE_TRANSITION`, `SETUP_ALREADY_COMPLETE`, `USERNAME_TAKEN` |
| 429 | `RATE_LIMITED` (login; `Retry-After` header in seconds) |
| 500 | `INTERNAL_ERROR` |

## Objects

```ts
type Role = "admin" | "reviewer" | "viewer";
type User = { id: number; username: string; display_name: string; role: Role;
              is_active: boolean; created_at: string; last_login_at: string | null };

type BatchStatus = "OPEN" | "PROCESSING" | "READY_FOR_REVIEW" | "CLOSED";
type Batch = { id: number; name: string; currency: string;
               period_start: string | null; period_end: string | null;
               status: BatchStatus; created_by: { id: number; display_name: string };
               created_at: string; closed_at: string | null; document_count: number };

type DocType = "INVOICE" | "RECEIPT" | "BANK_STATEMENT" | "TRANSACTION_LISTING" | "UNKNOWN";
type DocStatus = "UPLOADED" | "QUEUED" | "OCR_RUNNING" | "EXTRACTING" | "MAPPING_REQUIRED"
               | "EXTRACTED" | "NEEDS_REVIEW" | "VERIFIED" | "FAILED";
type Document = { id: number; batch_id: number; doc_type: DocType; doc_type_source: "AUTO" | "USER";
                  original_filename: string; mime_type: string; file_size_bytes: number;
                  page_count: number | null; status: DocStatus;
                  error_code: string | null; error_message: string | null;
                  uploaded_by: { id: number; display_name: string }; uploaded_at: string };

type BatchDetail = Batch & { documents: { total: number;
  by_type: Partial<Record<DocType, number>>; by_status: Partial<Record<DocStatus, number>> } };
```

## Endpoints

| Method and path | Role | Body / query | Success |
|---|---|---|---|
| GET `/health` | public | | 200 `{"status":"ok"\|"degraded","db":"ok","ollama":"ok"\|"unavailable","model":"qwen2.5:7b","model_present":bool,"ocr":{"paddleocr":bool,"tesseract":bool},"max_upload_mb":25}`; 503 with `status:"error", db:"error"` when the database is unusable. `degraded` = Ollama or the model is missing. |
| GET `/setup/status` | public | | `{"needs_setup": bool}` |
| POST `/setup/admin` | public, once | `{username, display_name, password}` | 201 `User`; also logs in (sets the cookie) |
| POST `/auth/login` | public | `{username, password}` | 200 `User` + cookie |
| POST `/auth/logout` | any | | 204, clears the cookie |
| GET `/auth/me` | any | | `User` |
| GET `/users` | admin | paging | list of `User` |
| POST `/users` | admin | `{username, display_name, password, role}` | 201 `User` |
| PATCH `/users/{id}` | admin | any of `{display_name, role, is_active, password}` | `User`; 409 `INVALID_STATE_TRANSITION` if no active admin would remain |
| GET `/batches` | any | paging, `status`, `q` (name contains) | list of `Batch`, newest first |
| POST `/batches` | reviewer | `{name, currency, period_start?, period_end?}` | 201 `Batch` |
| GET `/batches/{id}` | any | | `BatchDetail` |
| PATCH `/batches/{id}` | reviewer | any of `{name, period_start, period_end}` (null clears a date) | `Batch` |
| POST `/batches/{id}/close` | reviewer | | `Batch` |
| POST `/batches/{id}/reopen` | admin | | `Batch` (status `OPEN`) |
| DELETE `/batches/{id}` | admin | | 204; removes documents and files |
| POST `/batches/{id}/documents` | reviewer | multipart: `files` (1..n), `doc_type` = `AUTO` (default) or a `DocType` except `UNKNOWN` | 202, below |
| GET `/batches/{id}/documents` | any | paging, `doc_type`, `status`, `q` (filename contains) | list of `Document`, newest first |
| GET `/documents/{id}` | any | | `Document` |
| GET `/documents/{id}/file` | any | `?download=1` forces attachment | original bytes; PDF and images inline, the rest as attachment |
| DELETE `/documents/{id}` | reviewer | | 204 |

Field rules: username 3–50 characters of `[A-Za-z0-9._-]`, unique ignoring case; display name 1–100;
password 10–128; batch name 1–120; currency is three letters, stored uppercase; `period_start <= period_end`.
Text is trimmed (passwords are not).

### Upload response

```json
{
  "accepted": [{"document_id": 101, "filename": "inv.pdf", "status": "UPLOADED", "job_id": null}],
  "rejected": [{"filename": "notes.docx", "code": "UNSUPPORTED_FILE_TYPE", "message": "Allowed: PDF, PNG, JPG, XLSX, CSV."}]
}
```

- If at least one file is accepted the response is 202 and lists every outcome.
- If every file is rejected the response is an error: 409 when the first rejection is `DUPLICATE_UPLOAD`, else 400. The first rejection supplies `code` and `message`; `details` has `{"field": "<filename>", "issue": "<message>"}` per file.
- `job_id` is null and `status` is `UPLOADED` until Phase 2 adds the processing worker, which will return `QUEUED` and a job id.
- The web UI sends one request per file so that each file has its own type, progress bar and result.
