"""Report whether this computer has what DocuMatch AI needs. Changes nothing.

Usage, from the repository root:  backend\\.venv\\Scripts\\python scripts\\check_env.py
(macOS and Linux: backend/.venv/bin/python scripts/check_env.py;
 Docker: docker compose exec backend python scripts/check_env.py)
Exits with 1 when something needed now is missing.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MIN_PYTHON = (3, 11)
MIN_NODE = 22
MIN_FREE_GB = 10


def _version(executable: str | Path, flag: str = "--version") -> str | None:
    path = shutil.which(str(executable))
    if path is None:
        return None
    try:
        result = subprocess.run(  # noqa: S603
            [path, flag], capture_output=True, text=True, timeout=15, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = (result.stdout or result.stderr).strip().splitlines()
    return lines[0] if lines else "installed"


def _report(state: str, name: str, detail: str) -> None:
    print(f"[{state:^7}] {name:<12} {detail}")


def _check_tools() -> bool:
    python_ok = sys.version_info >= MIN_PYTHON
    _report("OK" if python_ok else "MISSING", "Python", sys.version.split()[0])

    if os.environ.get("DOCUMATCH_CONTAINER") == "1":
        # The backend image serves no frontend: the frontend image was built with Node.js.
        _report("OK", "Node.js", "not needed in the backend container")
        node_ok = True
    else:
        node = _version("node")
        node_ok = node is not None and int(node.lstrip("v").split(".")[0]) >= MIN_NODE
        _report(
            "OK" if node_ok else "MISSING",
            "Node.js",
            node or f"version {MIN_NODE} or later, from https://nodejs.org",
        )
    for name, command in (("Git", "git"), ("Docker", "docker")):
        version = _version(command)
        _report("OK" if version else "OPTIONAL", name, version or "not found")
    return python_ok and node_ok


def _check_application() -> bool:
    sys.path.insert(0, str(REPO_ROOT / "backend"))
    try:
        from app.clients.ollama import OllamaClient
        from app.config import Settings
        from app.pipelines.ocr import paddle_models_present
        from app.services.health import find_tesseract, ocr_availability
    except ImportError as error:
        _report("MISSING", "Backend", f"{error}. Run: pip install -e backend")
        return False
    settings = Settings()
    _report("OK", "Backend", "dependencies installed")

    tesseract = find_tesseract()
    _report(
        "OK" if tesseract else "MISSING",
        "Tesseract",
        (_version(tesseract) or str(tesseract))
        if tesseract
        else "winget install UB-Mannheim.TesseractOCR",
    )
    paddle = ocr_availability().paddleocr
    _report(
        "OK" if paddle else "OPTIONAL",
        "PaddleOCR",
        "installed" if paddle else 'pip install -e "backend[ocr]" (OCR uses Tesseract until then)',
    )
    models = paddle_models_present()
    _report(
        "OK" if models else "OPTIONAL",
        "OCR models",
        "downloaded" if models else "python scripts/download_models.py",
    )
    if not tesseract and not (paddle and models):
        _report("MISSING", "OCR", "scans and photos cannot be read without one of the two")

    ollama = OllamaClient(settings.ollama_base_url, settings.ollama_model)
    status = ollama.status()
    ollama.close()
    _report(
        "OK" if status.reachable else "MISSING",
        "Ollama",
        f"running at {settings.ollama_base_url}"
        if status.reachable
        else "not running: winget install Ollama.Ollama",
    )
    _report(
        "OK" if status.model_present else "MISSING",
        "Model",
        settings.ollama_model if status.model_present else f"ollama pull {settings.ollama_model}",
    )
    _report("INFO", "Data folder", str(settings.data_dir))
    return True


def main() -> int:
    ready = _check_tools()
    ready = _check_application() and ready
    free_gb = shutil.disk_usage(REPO_ROOT).free / 1024**3
    _report("OK" if free_gb >= MIN_FREE_GB else "LOW", "Free disk", f"{free_gb:.0f} GB")
    print("\nReady." if ready else "\nSome required items are missing.")
    return 0 if ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
