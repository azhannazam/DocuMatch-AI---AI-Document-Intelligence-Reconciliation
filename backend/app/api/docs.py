"""Interactive API documentation from bundled files, so that it works offline."""

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

from app.errors import not_found

_DIRECTORY = Path(__file__).resolve().parents[1] / "static" / "swagger-ui"
_ASSETS = {"swagger-ui-bundle.js", "swagger-ui.css", "init.js"}
_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
)

router = APIRouter(include_in_schema=False)


@router.get("/docs")
def docs_page() -> FileResponse:
    return FileResponse(_DIRECTORY / "index.html", headers={"Content-Security-Policy": _POLICY})


@router.get("/docs/{asset}")
def docs_asset(asset: str) -> FileResponse:
    if asset not in _ASSETS:
        raise not_found("File")
    return FileResponse(_DIRECTORY / asset)
