"""Static hosting for the Vite SPA build.

[INPUT]
- MYRM_FRONTEND_DIST_DIR (POS: directory containing the Vite dist output; defaults to the sibling frontend dist)
- app.core.security.auth.public_paths::is_backend_reserved_path (POS: backend-owned prefixes that never fall back to HTML)
- app.schemas.responses::BusinessCode, create_error_response (POS: standard backend 404 envelope)

[OUTPUT]
- resolve_frontend_dist_dir: locate the built SPA directory
- register_spa_static: mount the SPA static handler with index fallback after every API route

[POS]
Serves the same static frontend build as the desktop shell and SaaS Caddy: hashed assets are immutable, index.html and
the service worker are never cached, and unknown non-backend GET paths return index.html for client-side routes.
"""

from __future__ import annotations

import mimetypes
import os
from pathlib import Path
from urllib.parse import unquote

from fastapi import FastAPI
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.types import Receive, Scope, Send

from app.core.security.auth.public_paths import is_backend_reserved_path
from app.schemas.responses import BusinessCode, create_error_response

FRONTEND_DIST_ENV: str = "MYRM_FRONTEND_DIST_DIR"
_INDEX_HEADERS = {"Cache-Control": "no-cache, no-store, must-revalidate"}
_IMMUTABLE_HEADERS = {"Cache-Control": "public, max-age=31536000, immutable"}
_STATIC_HEADERS = {"Cache-Control": "public, max-age=3600"}
_NO_CACHE_FILES = frozenset({"sw.js", "index.html"})


def resolve_frontend_dist_dir() -> Path | None:
    """Return the configured dist directory, or the sibling frontend build when it exists."""
    configured = os.environ.get(FRONTEND_DIST_ENV, "").strip()
    if configured:
        candidate = Path(configured).expanduser()
    else:
        candidate = Path(__file__).resolve().parents[3] / "myrm-agent-frontend" / "dist"
    if (candidate / "index.html").is_file():
        return candidate.resolve()
    return None


def _header(scope: Scope, name: str) -> str:
    target = name.lower().encode("latin-1")
    for key, value in scope.get("headers", []):
        if key.lower() == target:
            return value.decode("latin-1")
    return ""


def _not_found() -> JSONResponse:
    return JSONResponse(
        status_code=404,
        content=create_error_response(code=BusinessCode.RESOURCE_NOT_FOUND, message="Requested resource not found").model_dump(
            mode="json"
        ),
    )


def _static_headers(relative_path: str) -> dict[str, str]:
    if relative_path.startswith("assets/"):
        return _IMMUTABLE_HEADERS
    if relative_path in _NO_CACHE_FILES or relative_path == "index.html":
        return _INDEX_HEADERS
    return _STATIC_HEADERS


class SpaStaticApp:
    """Serve built files from dist, falling back to index.html for client-side routes."""

    def __init__(self, dist_dir: Path) -> None:
        self._root = dist_dir.resolve()

    async def _file(self, scope: Scope, receive: Receive, send: Send, path: Path, headers: dict[str, str]) -> None:
        media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        response: Response = FileResponse(path, media_type=media_type, headers=headers)
        await response(scope, receive, send)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await _not_found()(scope, receive, send)
            return

        method = scope.get("method", "GET").upper()
        raw_path = unquote(scope.get("path", "/"))
        if method not in {"GET", "HEAD"} or "\x00" in raw_path or ".." in raw_path.split("/"):
            await _not_found()(scope, receive, send)
            return
        if is_backend_reserved_path(raw_path):
            await _not_found()(scope, receive, send)
            return

        relative = raw_path.lstrip("/")
        if relative:
            candidate = (self._root / relative).resolve()
            if candidate.is_relative_to(self._root) and candidate.is_file():
                await self._file(scope, receive, send, candidate, _static_headers(relative))
                return
            if Path(relative).suffix:
                await _not_found()(scope, receive, send)
                return

        accepts_html = "text/html" in _header(scope, "accept").lower() or not _header(scope, "accept")
        index = self._root / "index.html"
        if accepts_html and index.is_file():
            await self._file(scope, receive, send, index, _INDEX_HEADERS)
            return
        await _not_found()(scope, receive, send)


def register_spa_static(app: FastAPI, dist_dir: Path | None = None) -> bool:
    """Mount the SPA static app at the root; returns whether a dist build was mounted."""
    target = dist_dir.resolve() if dist_dir is not None else resolve_frontend_dist_dir()
    if target is None or not (target / "index.html").is_file():
        return False
    app.mount("/", SpaStaticApp(target), name="spa-static")
    return True


__all__ = ["FRONTEND_DIST_ENV", "SpaStaticApp", "register_spa_static", "resolve_frontend_dist_dir"]
