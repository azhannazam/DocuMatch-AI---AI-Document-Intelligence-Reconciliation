# Shortcuts for macOS, Linux and Git Bash. Windows users: see scripts/*.ps1.
PY = $(if $(wildcard backend/.venv/Scripts/python.exe),.venv/Scripts/python.exe,.venv/bin/python)

# The port the frontend's proxy also reads from .env.
BACKEND_PORT ?= $(or $(shell sed -n 's/^BACKEND_PORT=//p' .env 2>/dev/null),8000)

.PHONY: setup dev-backend dev-frontend lint test e2e seed eval

setup:
	cd backend && (test -d .venv || python3 -m venv .venv)
	cd backend && $$(ls .venv/bin/python .venv/Scripts/python.exe 2>/dev/null | head -1) -m pip install -e ".[dev,ocr]"
	cd backend && $(PY) ../scripts/download_models.py
	test -f .env || cp .env.example .env
	cd frontend && npm ci
	cd tests/e2e && npm ci

dev-backend:
	cd backend && $(PY) -m alembic upgrade head && $(PY) -m uvicorn app.main:app --reload --host 127.0.0.1 --port $(BACKEND_PORT)

dev-frontend:
	cd frontend && npm run dev

lint:
	cd backend && $(PY) -m ruff check . ../tests/backend ../scripts && $(PY) -m ruff format --check . ../tests/backend ../scripts && $(PY) -m mypy
	cd frontend && npm run lint && npm run format:check && npm run typecheck

test:
	cd backend && $(PY) -m pytest
	cd frontend && npm test

e2e:
	cd tests/e2e && npm test

# Loads sample-data/ into a "Demo" batch for an existing admin; the running app processes it.
seed:
	cd backend && $(PY) ../scripts/seed_demo.py

# A real evaluation run with Ollama (about 20 minutes on a GPU), stored for the dashboard.
eval:
	cd backend && $(PY) ../evaluation/run_eval.py
