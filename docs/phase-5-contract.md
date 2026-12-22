# Phase 5 contract — Deployment and documentation

Shared plan for the people and agents working on Phase 5. Spec: Section 16 Phase 5, Sections 14, 15 and 17.
Milestone M5 (release v1.0): every acceptance criterion in spec Section 17 passes; tag `v1.0.0`.

## Ground rules (all work streams)

- **Never touch the owner's data or settings.** `data/`, `data-backup-*/` and `.env` belong to the owner. Docker tests
  use their own Compose project name, their own volume, their own env file (`--env-file`, never the root `.env`, which
  Compose would otherwise read) and their own ports. Remove only containers, images, volumes and networks you created.
- Ports in use: owner's app 3000/3001 and 8000; browser tests 8100, 3100, 8199. Docker tests use **3200**; the
  screenshot and video instance uses **8300/3300**.
- Ollama runs on the host and belongs to the owner. Do not stop it or pull models.
- Never invent results. Report what was run and what was not.
- LF line endings. Do not run Prettier on `tests/e2e`. Paths contain `&`: call `node node_modules/...` directly.
- Decisions that differ from the spec go to the lead, who writes them into `docs/technical-design.md` from D59 onwards.
  Do not edit `technical-design.md` or `development-progress.md` yourself.

## Stream A — Docker and CI

Owner of: `backend/Dockerfile`, `frontend/Dockerfile`, `frontend/nginx.conf`, `docker-compose.yml`, `.dockerignore`
files, `.github/workflows/ci.yml`, `scripts/seed_demo.py`, `docs/installation.md`.

1. Backend image: `python:3.11-slim`, Tesseract, PaddleOCR installed (build argument `WITH_PADDLEOCR`, default on) and
   its models downloaded **at build time** (`scripts/download_models.py`), so a container works offline. System
   libraries Paddle needs. Runs as a non-root user. Includes `evaluation/dataset` (the Evaluation page reads it) and
   `sample-data` (for `seed_demo.py`). Health check stays.
2. Frontend image: Node build, Nginx on 3000, proxies `/api` to `backend:8000` (server-sent events unbuffered).
3. Compose (spec 15.3): `backend` with no published port; `frontend` publishing `${HOST:-127.0.0.1}:${FRONTEND_PORT:-3000}:3000`;
   `extra_hosts: host.docker.internal:host-gateway`; optional profile `ollama` (`ollama/ollama`, a named volume for
   models; the backend then uses `http://ollama:11434`).
   **Data location — decision D59:** the default is a named volume `documatch-data`, not the bind mount `./data` that
   the spec suggests. SQLite in WAL mode relies on shared memory and file locks that are unreliable across the Docker
   Desktop file share on Windows and macOS, and a named volume keeps container data apart from the native run's
   `data/`. Document how to back up the volume and how to use a bind mount on Linux. If testing shows the bind mount is
   fine, report it; the lead decides.
4. `scripts/seed_demo.py` (spec 15.3 step 5): loads `sample-data/` into a new batch named "Demo" through the
   application's own services, for an existing admin; idempotent or refuses a second time with a clear message. Works
   natively and with `docker compose exec backend python /app/scripts/seed_demo.py`. Tests for it.
5. CI: a `docker` job that builds both images (Buildx with the GitHub Actions cache) and smoke-tests Compose: up, wait
   until healthy, `GET /api/v1/health` through the frontend on port 3000 returns `db: ok` (Ollama is absent in CI, so
   its value is not checked), the SPA loads, then down. Replace `gitleaks/gitleaks-action@v2` (Node 20, deprecated)
   with the pinned gitleaks container image run directly over the full history.
6. Verify for real on this machine: build, `up`, create the admin through the UI or API, upload at least one PDF and
   one scan through the container with the host's Ollama, see extraction finish; seed demo; an evaluation run need not
   finish. Measure image sizes and build times.
7. `docs/installation.md`, the local installation guide: prerequisites (15.1), Path A Docker for Windows, macOS and
   Linux (Ollama networking per OS, R7), Path B native (Windows scripts, `make` on macOS/Linux), first run and admin,
   checking the install (15.7, `scripts/check_env.py`), offline use (15.6), phone access (link to
   `docs/phone-access.md`), updating, backing up and restoring, uninstalling, troubleshooting. Only commands that were
   run; say which platforms were actually tested (this machine is Windows 11 with Docker Desktop on WSL 2).

## Stream B — Phone browser pass

Owner of: `frontend/src/**` layout fixes, `tests/e2e/**` (new specs and `playwright.config.ts`).

1. Spec: every page usable at 360–430 px. Add Playwright coverage at **360 × 740** and **430 × 932** besides the
   existing 390 × 844 phone project. A page tour visits every route in `frontend/src/routes.tsx` with real content
   (setup, login, batches, batch overview, upload, documents, data, reconciliation, match by hand, exceptions list and
   one exception, exports, document review, column mapping, audit, evaluation with a stored run, settings, not found)
   and checks: no page-level horizontal scroll (`documentElement.scrollWidth <= clientWidth`; a wide table may scroll
   inside its own container), the main heading is visible, and the primary action on that page is reachable and at
   least 44 × 44 px or otherwise easy to tap.
2. The core flow on a phone (AC-13): upload, review a document, approve a match, decide an exception, export. One test
   at 360 px.
3. Look at screenshots of every page at 360 and 430 px yourself and fix what is cramped, clipped or overlapping, not
   only what the checks catch. Keep the desktop layout unchanged at 1440 px.
4. Add an automated check that the app makes no request to any host other than its own (spec 15.6: no fonts, scripts
   or images from the internet).
5. Run the whole E2E suite and Vitest; report counts.

## Stream C — Documentation

Owner of: `README.md`, `docs/evaluation.md`, `docs/architecture.md`, `docs/phone-access.md`, `evaluation/README.md`.

1. `docs/evaluation.md` (spec 14): methodology and the latest real results, from `evaluation/README.md` and
   `evaluation/results/20261222-122301-qwen2.5-7b.{md,json}`, including the owner's in-app run #1 of 2026-12-22, which
   gave the same figures. No figure that is not in those files.
2. README in the order of spec 14.1: 1 problem; 2 what makes it an AI application; 3 architecture diagram; 4 features
   and screenshots; 5 technologies; 6 installation; 7 how to run locally; 8 phone access; 9 AI evaluation results;
   10 known limitations and future improvements. Screenshots go in `docs/screenshots/` (stream D); leave clearly marked
   placeholders `<!-- SCREENSHOTS -->` and `<!-- DEMO VIDEO -->` for the lead. Installation is short and links to
   `docs/installation.md` (stream A writes it). Features must all be implemented: check against the code.
3. `docs/architecture.md`: deployment view (Compose services, volumes, ports, host Ollama or the `ollama` profile), and
   Phase 5 status.
4. Review `docs/phone-access.md` for the Docker path (`HOST=0.0.0.0`) as well as `dev.ps1 -Lan`.

## Stream D — Screenshots and demo video (after B)

A real instance on 8300/3300 with a temporary data folder and the host's Ollama. Process `sample-data/`, store one
real evaluation run in that instance, then capture desktop (1440 × 900) and phone (390 × 844) screenshots of the main
pages into `docs/screenshots/`, and record a scripted walkthrough of the real app with Playwright video into
`docs/demo/`. No mock data on screen. Keep files small (PNG optimised; video under 25 MB).

## Stream E — QA (after A–D)

Two testers, each reporting GO or NO-GO with findings by severity:

1. **Deployment QA:** a fresh clone into a temporary folder, follow `docs/installation.md` literally for the Docker
   path with its own project name, volume and port; check health, first run, upload, seed demo, restart persistence,
   the `ollama` profile file, CI changes; try the native-path instructions read-only for errors.
2. **Acceptance QA:** AC-1 to AC-27 one by one, with evidence or a clear "needs the owner" (real phone, real network
   disconnect, clean machine); README and docs checked against the running code.

## Needs the owner

- AC-13 on a real phone, AC-14 with the internet really disconnected, AC-20 on a clean machine if one is available.
- AC-26: a demo video may be re-recorded with narration by the owner; the scripted recording is real but silent.
- Spec 14.2 repository name, description and topics on GitHub.
