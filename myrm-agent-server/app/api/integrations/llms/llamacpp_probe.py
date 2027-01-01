"""Bounded local llama.cpp ``/props?autoload=false`` context-window probe.

[INPUT]
- httpx::AsyncClient (POS: caller-supplied client)
- myrm_agent_harness.core.security.http.secure_fetch::secure_request (POS: SSRF-guarded HTTP fetch)

[OUTPUT]
- parse_llamacpp_props_n_ctx: extract ``default_generation_settings.n_ctx`` from a ``/props`` JSON body
- probe_llamacpp_props: bounded read-only probe with ``autoload=false`` (404/501/errors silently skipped)

[POS]
Local-only read-only metadata probe for llama.cpp servers invoked exclusively from
``discovery.py`` on trusted local/split-stack hosts in local deploy mode. Never loads models.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence

import httpx
from myrm_agent_harness.core.security.http.secure_fetch import secure_request

_LLAMACPP_PROBE_TIMEOUT_S = 3.0
_MAX_LLAMACPP_PROBES = 4
_MAX_PROPS_BYTES = 512 * 1024


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value <= 0:
        return None
    return int(value)


def parse_llamacpp_props_n_ctx(payload: object) -> int | None:
    """Return ``default_generation_settings.n_ctx`` from a llama.cpp ``/props`` payload, or None."""
    if not isinstance(payload, Mapping):
        return None
    gen = payload.get("default_generation_settings")
    if isinstance(gen, Mapping):
        n_ctx = _positive_int(gen.get("n_ctx"))
        if n_ctx is not None:
            return n_ctx
    return _positive_int(payload.get("n_ctx"))


def _props_endpoint_url(base_url: str) -> str:
    cleaned = base_url.strip().rstrip("/")
    for suffix in ("/v1/models", "/api/v1/models", "/v1", "/api/v1"):
        if cleaned.lower().endswith(suffix):
            cleaned = cleaned[: -len(suffix)].rstrip("/")
            break
    return f"{cleaned}/props" if cleaned else ""


async def probe_llamacpp_props(
    client: httpx.AsyncClient,
    base_url: str,
    model_names: Sequence[str],
    *,
    headers: Mapping[str, str] | None = None,
    allowed_internal_hosts: list[str] | None = None,
    timeout_s: float = _LLAMACPP_PROBE_TIMEOUT_S,
    max_probes: int = _MAX_LLAMACPP_PROBES,
) -> dict[str, int]:
    """Probe llama.cpp ``/props?model=...&autoload=false`` on local hosts; silently skip 404/501/errors."""
    props_url = _props_endpoint_url(base_url)
    if not props_url or max_probes <= 0:
        return {}

    candidates: list[str] = []
    seen: set[str] = set()
    for name in model_names:
        cleaned = name.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            candidates.append(cleaned)
            if len(candidates) >= max_probes:
                break
    if not candidates:
        return {}

    results: dict[str, int] = {}
    for model_name in candidates:
        response: httpx.Response | None = None
        try:
            response = await secure_request(
                client,
                "GET",
                props_url,
                headers=dict(headers) if headers else None,
                params={"model": model_name, "autoload": "false"},
                timeout=timeout_s,
                allowed_internal_hosts=allowed_internal_hosts,
            )
            if response.status_code in (404, 405, 501):
                # Endpoint is not llama.cpp or does not support /props: stop probing immediately.
                break
            if response.status_code != 200:
                continue
            raw = await response.aread()
            if len(raw) > _MAX_PROPS_BYTES:
                continue
            payload = json.loads(raw.decode("utf-8", errors="replace"))
        except Exception:
            break
        finally:
            if response is not None:
                await response.aclose()

        n_ctx = parse_llamacpp_props_n_ctx(payload)
        if n_ctx is not None:
            results[model_name] = n_ctx

    return results
