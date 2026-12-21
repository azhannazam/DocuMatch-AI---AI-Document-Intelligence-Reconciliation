# Development progress

Updated 2026-12-21. Phases follow section 16 of the specification.

| Phase | Milestone | State |
|---|---|---|
| 1 Foundation | M1 | Built, tested, CI green. One open check: a real phone |
| 2 AI integration | M2 | Not started |
| 3 Intelligent processing | M3 | Not started |
| 4 Engineering quality | M4 | Not started |
| 5 Deployment and documentation | M5 | Not started |

## M1 checklist

| Check | Result | Evidence |
|---|---|---|
| Start the application locally | Pass | `scripts/dev.ps1` |
| Use it from a desktop browser | Pass | Browser tests, Chromium at 1440 × 900 |
| Use it from a phone on the same network | **Open** | Works at the laptop's Wi-Fi address and at phone size, but only from the laptop itself. Needs a try on a real phone |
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

## Open points

- Docker is not installed on the development machine, so the Docker files are untested (Phase 5).
- Not tested: Safari, Firefox, a real phone camera, a screen reader.
- PaddleOCR is not installed yet; it is the first thing to settle in Phase 2. Tesseract, Ollama and `qwen2.5:7b` are ready.
