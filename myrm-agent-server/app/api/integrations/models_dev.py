"""models.dev model catalog SWR proxy, disk cache, and Harness atomic catalog overlay refresher.

[INPUT]
- myrm_agent_harness.infra.data_dir::resolve_data_dir (POS: persistent local data directory for atomic disk cache)
- myrm_agent_harness.infra.tls_compat::create_httpx_client (POS: TLS-aware outbound httpx client)
- myrm_agent_harness.toolkits.llms.catalog::apply_catalog_overlay, catalog_generation, load_bundled_models_dev_fallback,
  models_dev_to_catalog_entries, project_models_dev_catalog (POS: shared projection and atomic Harness catalog swap)
- app.core.utils.errors::external_service_error (POS: structured 502 error when upstream and fallbacks are all unavailable)

[OUTPUT]
- router: ``GET /`` (SWR + ETag + gzip projected catalog inside standard success envelope) and ``POST /refresh``
- warmup_models_dev_catalog: non-blocking Server lifespan startup hook hydrating disk/bundled fallback and refreshing

[POS]
Server-side single source of truth proxy for models.dev. Serves a trimmed projection (~320 KB gzip) with 4h SWR TTL,
per-URL ETag 304 validation, 5m failure backoff, atomic disk persistence with corrupt-file quarantine and read-only FS
degradation, bundled offline cold-start fallback, and off-loop Harness catalog hot-reload.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from myrm_agent_harness.infra.data_dir import resolve_data_dir
from myrm_agent_harness.infra.tls_compat import create_httpx_client
from myrm_agent_harness.toolkits.llms.catalog import (
    CatalogSwapSummary,
    apply_catalog_overlay,
    catalog_generation,
    load_bundled_models_dev_fallback,
    models_dev_to_catalog_entries,
    project_models_dev_catalog,
)

from app.core.utils.errors import external_service_error
from app.core.utils.response_utils import success_response

logger = logging.getLogger(__name__)

router = APIRouter()

_DEFAULT_CATALOG_URL: Final[str] = "https://models.dev/api.json"
_FETCH_TIMEOUT_S: Final[float] = 15.0
_CACHE_TTL_S: float = 4 * 3600.0
_FAILURE_BACKOFF_S: float = 300.0
_ENVELOPE_HEAD: Final[bytes] = b'{"success":true,"code":0,"data":'
_ENVELOPE_TAIL: Final[bytes] = b"}"
_CACHE_DIR_NAME: Final[str] = "catalog_cache"
_PAYLOAD_FILE: Final[str] = "models_dev_projected.json"
_META_FILE: Final[str] = "models_dev_meta.json"


def _catalog_url() -> str:
    override = os.environ.get("MYRM_MODELS_DEV_URL", "").strip()
    return override if override.startswith(("http://", "https://")) else _DEFAULT_CATALOG_URL


def _auto_refresh_enabled() -> bool:
    return os.environ.get("MYRM_CATALOG_AUTO_REFRESH", "1").strip().lower() not in {"0", "false", "no", "off"}


@dataclass(frozen=True, slots=True)
class _CachedEnvelope:
    plain_envelope: bytes
    gzip_envelope: bytes
    source: str
    updated_at: float


@dataclass(frozen=True, slots=True)
class _ProcessedCatalog:
    projected_json: bytes
    plain_envelope: bytes
    gzip_envelope: bytes
    swap_summary: CatalogSwapSummary


def _process_raw_catalog_sync(raw_bytes: bytes, *, source: str) -> _ProcessedCatalog:
    """Parse raw or projected models.dev JSON off the event loop, project, gzip, and update Harness catalog."""
    parsed: object = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("models.dev payload is not a JSON object")
    projected = project_models_dev_catalog(parsed)
    projected_json = json.dumps(projected, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    plain_envelope = _ENVELOPE_HEAD + projected_json + _ENVELOPE_TAIL
    gzip_envelope = gzip.compress(plain_envelope, compresslevel=6)
    overlay_entries = models_dev_to_catalog_entries(parsed)
    swap_summary = apply_catalog_overlay(overlay_entries, source=source)
    return _ProcessedCatalog(
        projected_json=projected_json,
        plain_envelope=plain_envelope,
        gzip_envelope=gzip_envelope,
        swap_summary=swap_summary,
    )


class _CatalogDiskStore:
    """Atomic disk cache with per-URL ETag metadata, corrupt-file quarantine, and read-only FS degradation."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self._explicit_dir = cache_dir

    def _dir(self) -> Path:
        if self._explicit_dir is not None:
            return self._explicit_dir
        return resolve_data_dir() / _CACHE_DIR_NAME

    def _quarantine(self, path: Path) -> None:
        try:
            if path.exists():
                target = path.with_name(f"{path.name}.corrupt.{int(time.time())}")
                os.replace(path, target)
        except OSError as exc:
            logger.warning("Failed to quarantine corrupt catalog cache %s: %s", path, exc)

    def _atomic_write(self, path: Path, data: bytes) -> bool:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f".{path.name}.{os.getpid()}.{time.monotonic_ns()}.tmp")
            with tmp.open("wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
            return True
        except OSError as exc:
            logger.warning("Catalog disk cache write degraded to memory-only (%s): %s", path, exc)
            return False

    def load(self) -> tuple[bytes, dict[str, str], float] | None:
        """Return ``(projected_json_bytes, etags_by_url, saved_epoch)`` or None on miss/corruption."""
        base = self._dir()
        payload_path = base / _PAYLOAD_FILE
        meta_path = base / _META_FILE
        if not payload_path.is_file():
            return None
        try:
            raw = payload_path.read_bytes()
            parsed: object = json.loads(raw.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("disk payload is not a JSON object")
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            logger.warning("Quarantining corrupt catalog disk cache %s: %s", payload_path, exc)
            self._quarantine(payload_path)
            return None

        etags: dict[str, str] = {}
        saved_at = 0.0
        if meta_path.is_file():
            try:
                meta: object = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(meta, Mapping):
                    raw_etags = meta.get("etags")
                    if isinstance(raw_etags, Mapping):
                        etags = {str(k): str(v) for k, v in raw_etags.items() if isinstance(k, str) and isinstance(v, str)}
                    ts = meta.get("saved_at")
                    if isinstance(ts, (int, float)):
                        saved_at = float(ts)
            except (OSError, ValueError) as exc:
                logger.warning("Quarantining corrupt catalog meta cache %s: %s", meta_path, exc)
                self._quarantine(meta_path)
        return raw, etags, saved_at

    def save(self, projected_json: bytes, *, etags: Mapping[str, str], saved_at: float) -> bool:
        base = self._dir()
        ok_payload = self._atomic_write(base / _PAYLOAD_FILE, projected_json)
        meta_bytes = json.dumps({"etags": dict(etags), "saved_at": saved_at}, separators=(",", ":")).encode("utf-8")
        ok_meta = self._atomic_write(base / _META_FILE, meta_bytes)
        return ok_payload and ok_meta


class _CatalogCache:
    """SWR + ETag 304 + 5m backoff + atomic disk/bundled fallback + Harness hot-reload coordinator."""

    def __init__(self, *, disk_store: _CatalogDiskStore | None = None, allow_bundled_fallback: bool = True) -> None:
        self._disk = disk_store or _CatalogDiskStore()
        self._allow_bundled_fallback = allow_bundled_fallback
        self._cached: _CachedEnvelope | None = None
        self._etags: dict[str, str] = {}
        self._expires_at: float = 0.0
        self._backoff_until: float = 0.0
        self._disk_loaded: bool = False
        self._inflight: asyncio.Task[tuple[_CachedEnvelope, CatalogSwapSummary | None, bool]] | None = None
        self._bg_tasks: set[asyncio.Task[object]] = set()

    def _schedule_background_refresh(self) -> None:
        if self._inflight is not None or time.monotonic() < self._backoff_until:
            return
        task: asyncio.Task[object] = asyncio.create_task(self._refresh_best_effort())
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def _refresh_best_effort(self) -> None:
        try:
            await self._run_singleflight(force=False)
        except Exception as exc:
            logger.debug("Background models.dev SWR refresh deferred: %s", exc)

    async def _hydrate_disk_if_needed(self) -> None:
        if self._disk_loaded or self._cached is not None:
            return
        self._disk_loaded = True
        loaded = await asyncio.to_thread(self._disk.load)
        if loaded is None:
            return
        raw_bytes, etags, saved_at = loaded
        try:
            processed = await asyncio.to_thread(_process_raw_catalog_sync, raw_bytes, source="disk_cache")
        except ValueError:
            return
        self._etags = dict(etags)
        age = max(0.0, time.time() - saved_at) if saved_at > 0 else _CACHE_TTL_S
        remaining = max(0.0, _CACHE_TTL_S - age)
        self._cached = _CachedEnvelope(
            plain_envelope=processed.plain_envelope,
            gzip_envelope=processed.gzip_envelope,
            source="disk_cache",
            updated_at=saved_at or time.time(),
        )
        self._expires_at = time.monotonic() + remaining

    async def _hydrate_bundled_fallback(self) -> _CachedEnvelope | None:
        if not self._allow_bundled_fallback:
            return None
        fallback_bytes = await asyncio.to_thread(load_bundled_models_dev_fallback)
        if not fallback_bytes:
            return None
        try:
            processed = await asyncio.to_thread(_process_raw_catalog_sync, fallback_bytes, source="bundled_fallback")
        except ValueError:
            return None
        env = _CachedEnvelope(
            plain_envelope=processed.plain_envelope,
            gzip_envelope=processed.gzip_envelope,
            source="bundled_fallback",
            updated_at=time.time(),
        )
        self._cached = env
        self._expires_at = 0.0  # stale immediately so next eligible window refreshes from network
        return env

    async def get(self) -> _CachedEnvelope:
        await self._hydrate_disk_if_needed()
        now = time.monotonic()
        if self._cached is not None:
            if now < self._expires_at:
                return self._cached
            # Stale-while-revalidate: serve stale immediately and refresh asynchronously unless backed off.
            if now >= self._backoff_until:
                self._schedule_background_refresh()
            return self._cached

        try:
            env, _, _ = await self._run_singleflight(force=False)
            return env
        except Exception:
            fallback = await self._hydrate_bundled_fallback()
            if fallback is not None:
                return fallback
            raise

    async def refresh(self, *, force: bool = True) -> tuple[_CachedEnvelope, CatalogSwapSummary | None, bool]:
        await self._hydrate_disk_if_needed()
        return await self._run_singleflight(force=force)

    async def _run_singleflight(
        self,
        *,
        force: bool,
    ) -> tuple[_CachedEnvelope, CatalogSwapSummary | None, bool]:
        if not force and time.monotonic() < self._backoff_until and self._cached is not None:
            return self._cached, None, True
        if self._inflight is None:
            self._inflight = asyncio.create_task(self._fetch_and_apply())
        return await self._inflight

    async def _fetch_and_apply(self) -> tuple[_CachedEnvelope, CatalogSwapSummary | None, bool]:
        url = _catalog_url()
        headers: dict[str, str] = {"Accept": "application/json", "Accept-Encoding": "gzip"}
        if (etag := self._etags.get(url)) and self._cached is not None:
            headers["If-None-Match"] = etag

        try:
            try:
                async with create_httpx_client(timeout=_FETCH_TIMEOUT_S, follow_redirects=True) as client:
                    response = await client.get(url, headers=headers)
                    if response.status_code == 304 and self._cached is not None:
                        self._expires_at = time.monotonic() + _CACHE_TTL_S
                        self._backoff_until = 0.0
                        return self._cached, None, True
                    response.raise_for_status()
            except httpx.TimeoutException as exc:
                self._backoff_until = time.monotonic() + _FAILURE_BACKOFF_S
                logger.warning("models.dev catalog request timed out: %s", exc)
                if self._cached is not None:
                    return self._cached, None, True
                raise external_service_error("models.dev", "models.dev request timed out") from exc
            except httpx.HTTPError as exc:
                self._backoff_until = time.monotonic() + _FAILURE_BACKOFF_S
                logger.warning("models.dev catalog request failed: %s", exc)
                if self._cached is not None:
                    return self._cached, None, True
                raise external_service_error("models.dev", "Failed to fetch models.dev data") from exc

            body = response.content
            if not body[:64].lstrip().startswith(b"{"):
                self._backoff_until = time.monotonic() + _FAILURE_BACKOFF_S
                logger.warning("models.dev catalog is not a JSON object (%d bytes)", len(body))
                if self._cached is not None:
                    return self._cached, None, True
                raise external_service_error("models.dev", "models.dev returned an unexpected payload")

            try:
                processed = await asyncio.to_thread(_process_raw_catalog_sync, body, source="models_dev_swr")
            except ValueError as exc:
                self._backoff_until = time.monotonic() + _FAILURE_BACKOFF_S
                logger.warning("models.dev catalog failed JSON validation: %s", exc)
                if self._cached is not None:
                    return self._cached, None, True
                raise external_service_error("models.dev", "models.dev returned an unexpected payload") from exc

            resp_etag = response.headers.get("etag")
            if isinstance(resp_etag, str) and resp_etag.strip():
                self._etags[url] = resp_etag.strip()

            now_epoch = time.time()
            env = _CachedEnvelope(
                plain_envelope=processed.plain_envelope,
                gzip_envelope=processed.gzip_envelope,
                source="models_dev_swr",
                updated_at=now_epoch,
            )
            self._cached = env
            self._expires_at = time.monotonic() + _CACHE_TTL_S
            self._backoff_until = 0.0
            await asyncio.to_thread(self._disk.save, processed.projected_json, etags=self._etags, saved_at=now_epoch)
            logger.info(
                "models.dev catalog hot-reloaded (gen=%d, added=%d, updated=%d, total=%d)",
                processed.swap_summary.generation,
                processed.swap_summary.added,
                processed.swap_summary.updated,
                processed.swap_summary.total,
            )
            return env, processed.swap_summary, False
        finally:
            self._inflight = None


_catalog_cache = _CatalogCache()


async def warmup_models_dev_catalog() -> None:
    """Hydrate cached/bundled catalog and perform one best-effort background refresh during server warmup."""
    if not _auto_refresh_enabled():
        return
    try:
        await _catalog_cache.get()
    except Exception as exc:
        logger.warning("Initial models.dev catalog warmup failed (keeping bundled snapshot): %s", exc)


@router.get("")
async def get_models_dev_catalog(request: Request) -> Response:
    """Return the projected models.dev catalog inside the standard success envelope (with optional gzip)."""
    cached = await _catalog_cache.get()
    accept_encoding = request.headers.get("accept-encoding", "")
    if "gzip" in accept_encoding.lower():
        return Response(
            content=cached.gzip_envelope,
            media_type="application/json",
            headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding"},
        )
    return Response(content=cached.plain_envelope, media_type="application/json")


@router.post("/refresh")
async def refresh_models_dev_catalog() -> JSONResponse:
    """Force an immediate refresh of the models.dev catalog and Harness runtime snapshot."""
    cached, summary, not_modified = await _catalog_cache.refresh(force=True)
    return success_response(
        data={
            "source": cached.source,
            "not_modified": not_modified,
            "generation": summary.generation if summary is not None else catalog_generation(),
            "added": summary.added if summary is not None else 0,
            "updated": summary.updated if summary is not None else 0,
            "removed": summary.removed if summary is not None else 0,
            "total": summary.total if summary is not None else 0,
        }
    )
