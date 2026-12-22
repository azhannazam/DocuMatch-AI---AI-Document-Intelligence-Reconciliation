# syntax=docker/dockerfile:1
# Build context: the repository root (see docker-compose.yml and the root .dockerignore).
#   docker build -f backend/Dockerfile .                                  PaddleOCR + Tesseract
#   docker build -f backend/Dockerfile --build-arg WITH_PADDLEOCR=0 .     Tesseract only, smaller
FROM python:3.11-slim

ARG WITH_PADDLEOCR=1

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    # The code is run from /app/backend rather than installed, so that app/config.py finds the
    # repository root at /app (evaluation/dataset, sample-data, scripts).
    PYTHONPATH=/app/backend \
    DATA_DIR=/app/data \
    # PaddleOCR's models live in the image, outside the data volume, and are never fetched again.
    PADDLE_PDX_CACHE_HOME=/opt/paddlex \
    PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True \
    HF_HUB_OFFLINE=1 \
    HOME=/home/app \
    # Tells scripts/check_env.py that Node.js is not needed here.
    DOCUMATCH_CONTAINER=1 \
    # Only the frontend container can reach the API, so the client address Nginx forwards is trusted.
    FORWARDED_ALLOW_IPS=*

# Tesseract is the fallback OCR engine. libgomp1, libgl1 and libglib2.0-0 are what Paddle and
# OpenCV need at run time.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && if [ "$WITH_PADDLEOCR" = "1" ]; then \
         apt-get install -y --no-install-recommends libgomp1 libgl1 libglib2.0-0; \
       fi \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --home-dir /home/app --uid 1000 --user-group app

WORKDIR /app/backend

# Dependencies first, from pyproject.toml alone, so that a code change does not reinstall them.
COPY backend/pyproject.toml ./
RUN python - > /tmp/requirements.txt <<'EOF'
import os, tomllib
project = tomllib.load(open("pyproject.toml", "rb"))["project"]
wanted = list(project["dependencies"])
if os.environ["WITH_PADDLEOCR"] == "1":
    wanted += project["optional-dependencies"]["ocr"]
print("\n".join(wanted))
EOF
RUN pip install -r /tmp/requirements.txt && rm /tmp/requirements.txt

COPY backend/alembic.ini ./
COPY backend/alembic/ ./alembic/
COPY backend/app/ ./app/
COPY scripts/ /app/scripts/

# Download the OCR models at build time, so a container works without the internet.
RUN if [ "$WITH_PADDLEOCR" = "1" ]; then \
      HF_HUB_OFFLINE=0 PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=False python /app/scripts/download_models.py \
      && rm -rf /home/app/.cache /root/.cache /tmp/*; \
    fi \
    && mkdir -p /opt/paddlex /app/data \
    && chown -R app:app /opt/paddlex /app/data /home/app

COPY evaluation/dataset/ /app/evaluation/dataset/
COPY sample-data/ /app/sample-data/

USER app
# Scripts can be named as in the repository: python scripts/seed_demo.py
WORKDIR /app
VOLUME ["/app/data"]
EXPOSE 8000

# The application migrates the database itself on startup (app/db.py).
HEALTHCHECK --interval=10s --timeout=5s --start-period=60s --retries=5 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=4)"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
