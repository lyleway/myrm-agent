"""Per-app web app manifest served without a session.

[INPUT]
- FastAPI path parameter `artifact_id` and query parameter `name` (POS: install identity and display name supplied by the host page)
- shared/config/app_manifest_vectors.json (POS: cross-runtime contract vectors shared with the frontend and control plane)

[OUTPUT]
- build_app_manifest: the web app manifest for a valid app id, or None for an invalid one
- router: GET /apps/{artifact_id}/manifest.webmanifest with manifest+json content type and public one-hour caching

[POS]
Browsers fetch manifests without credentials, so this route is public and carries only what its address supplies: the id
is validated for shape and the name is cleaned and bounded here, never read from storage. The frontend and SaaS control
plane implement the same pure transformation against the shared vectors.
"""

from __future__ import annotations

import re
import unicodedata

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse, Response

APP_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
NAME_MAX = 45
SHORT_NAME_MAX = 12
FALLBACK_NAME = "MyrmAgent"
_ICONS = [
    {"src": "/icons/icon-192x192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
    {"src": "/icons/icon-512x512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
]

router = APIRouter(prefix="/apps", tags=["apps"])


def _clean_name(raw: str | None) -> str:
    text = raw or ""
    text = "".join(" " if unicodedata.category(ch) in {"Cc", "Cf"} else ch for ch in text)
    text = re.sub(r"\s+", " ", text).strip()
    name = text[:NAME_MAX]
    return name or FALLBACK_NAME


def build_app_manifest(artifact_id: str, raw_name: str | None) -> dict[str, object] | None:
    if not APP_ID_PATTERN.match(artifact_id):
        return None
    name = _clean_name(raw_name)
    scope = f"/apps/{artifact_id}/"
    return {
        "id": scope,
        "name": name,
        "short_name": name[:SHORT_NAME_MAX],
        "start_url": f"{scope}?mode=focused",
        "scope": scope,
        "display": "standalone",
        "background_color": "#0a0a0a",
        "theme_color": "#0a0a0a",
        "icons": _ICONS,
    }


@router.get("/{artifact_id}/manifest.webmanifest")
async def app_manifest(artifact_id: str, name: str | None = Query(None)) -> Response:
    manifest = build_app_manifest(artifact_id, name)
    if manifest is None:
        return Response(status_code=404)
    return JSONResponse(
        manifest,
        media_type="application/manifest+json",
        headers={"Cache-Control": "public, max-age=3600", "X-Content-Type-Options": "nosniff"},
    )


__all__ = ["build_app_manifest", "router"]
