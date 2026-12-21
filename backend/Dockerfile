# Build context is the repository root (see docker-compose.yml). Untested until Phase 5.
FROM python:3.11-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app/backend
COPY backend/ ./
COPY scripts/ /app/scripts/
# Editable, so app/config.py still finds the repository root at /app.
RUN pip install --no-cache-dir -e .

ENV PYTHONUNBUFFERED=1 DATA_DIR=/app/data
HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=5 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=4)"]
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
