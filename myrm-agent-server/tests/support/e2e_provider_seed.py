"""@input: urllib (stdlib), tests.support.test_secrets::TestSecrets (POS: [T] secrets loader)
@output: ResolvedE2ELlmEndpoints, resolve_e2e_llm_endpoints(), probe_openai_compatible_base(), probe_llm_api_key(), upsert_provider(), infer_provider_id(), strip_provider_prefix()
@pos: [T] Shared LIVE Chrome E2E provider-seed SSOT — single upsert + LLM endpoint resolve with OmniRoute gateway preflight (fail-fast on a misconfigured gateway; a run that names no model takes DEFAULT_E2E_MODEL).
"""

from __future__ import annotations

import atexit
import hashlib
import json
import os
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from tests.support.test_secrets import TestSecrets, effective_test_secrets

NONEXISTENT_MODEL_ID = "__e2e_nonexistent_model__"
_LOCAL_GATEWAY_HOST = "localhost:20128"
_SNAPSHOT_FILE_NAME = "e2e-provider-seed.json"
# Data root of the shared dev stack (`dev_default_data_dir` in scripts/dev/lib/dev_state_paths.sh),
# never the real user's ~/.myrm; test_dev_default_data_dir_isolation pins the two together.
_SHARED_DEV_DATA_DIR = "~/.local/share/myrm-dev/data"
# A free upstream behind a gateway needs 3 to 18 seconds for a one-word prompt on a loaded host. A refused key or a retired
# model is answered at once, so a long wait only turns a slow answer into a pass and never hides a refusal.
_CHAT_PROBE_TIMEOUT_SEC = 30.0


@dataclass(frozen=True)
class ResolvedE2ELlmEndpoints:
    basic_base_url: str
    basic_model: str
    basic_api_key: str
    lite_base_url: str
    lite_model: str
    lite_api_key: str


def probe_openai_compatible_base(base_url: str, *, timeout_sec: float = 3.0) -> bool:
    """Return True when ``GET {base_url}/models`` responds with HTTP 200."""
    url = f"{base_url.rstrip('/')}/models"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            return int(resp.status) == 200
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return False


def _chat_probe_model(base_url: str, model: str) -> str:
    """Return model id for chat probe.

    OmniRoute combo mappings match full patterns (e.g. ``openai-like/agnes-2.5-flash``).
    Direct upstream APIs expect the bare model id after the provider prefix.
    """
    if _LOCAL_GATEWAY_HOST in base_url:
        return model
    return model.split("/", 1)[1] if "/" in model else model


def _chat_probe_max_tokens(base_url: str) -> int:
    """Reasoning models on OmniRoute combos need more than one output token."""
    return 16 if _LOCAL_GATEWAY_HOST in base_url else 1


def _probe_llm_api_key_once(
    base_url: str,
    api_key: str,
    model: str,
    *,
    timeout_sec: float = _CHAT_PROBE_TIMEOUT_SEC,
) -> bool:
    """Single attempt: return True when a minimal chat completion succeeds."""
    model_id = _chat_probe_model(base_url, model)
    payload = json.dumps(
        {
            "model": model_id,
            "messages": [{"role": "user", "content": "hi"}],
            "max_tokens": _chat_probe_max_tokens(base_url),
        }
    ).encode("utf-8")
    url = f"{base_url.rstrip('/')}/chat/completions"
    headers: dict[str, str] = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "Myrm-E2E/1.0",
    }
    if "opencode.ai" in (base_url or "").lower() or "opencode" in (model or "").lower():
        headers["x-opencode-session"] = "e2e-preflight-session"
    try:
        req = urllib.request.Request(
            url,
            data=payload,
            method="POST",
            headers=headers,
        )
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            return int(resp.status) == 200
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return False


def probe_llm_api_key(
    base_url: str,
    api_key: str,
    model: str,
    *,
    timeout_sec: float = _CHAT_PROBE_TIMEOUT_SEC,
    retries: int = 3,
    retry_delay_sec: float = 1.5,
) -> bool:
    """Return True when chat preflight succeeds; retries absorb transient rate limits."""
    attempts = max(1, retries)
    for attempt in range(attempts):
        if _probe_llm_api_key_once(base_url, api_key, model, timeout_sec=timeout_sec):
            return True
        if attempt + 1 < attempts:
            time.sleep(retry_delay_sec * (attempt + 1))
    return False


def resolve_e2e_llm_endpoints(
    secrets: TestSecrets | None = None,
) -> ResolvedE2ELlmEndpoints:
    """Resolve LIVE E2E LLM endpoints from ``.env.test`` and the process environment; a run that names no model takes ``DEFAULT_E2E_MODEL``; fail fast when OmniRoute :20128 is misconfigured."""
    resolved = secrets or effective_test_secrets()
    basic_url = resolved.basic_base_url
    lite_url = resolved.lite_base_url or basic_url
    basic_model = resolved.basic_model
    lite_model = resolved.lite_model
    basic_key = resolved.basic_api_key
    lite_key = resolved.lite_api_key or basic_key

    missing = [name for name, value in (("BASIC_API_KEY", basic_key), ("BASIC_BASE_URL", basic_url)) if not value]
    if missing:
        raise RuntimeError(
            f"LIVE E2E needs {', '.join(missing)} from .env.test or the process environment, and neither sets it "
            "(is every model group in .env.test commented out?)"
        )

    uses_local_gateway = _LOCAL_GATEWAY_HOST in basic_url or _LOCAL_GATEWAY_HOST in lite_url
    if uses_local_gateway:
        gateway_reachable = probe_openai_compatible_base(basic_url)
        gateway_auth_ok = probe_llm_api_key(basic_url, basic_key, basic_model) if gateway_reachable else False
        if not gateway_reachable:
            raise RuntimeError(
                f"OmniRoute gateway {_LOCAL_GATEWAY_HOST} unreachable — start with: bash ~/.omniroute/start-omniroute.sh"
            )
        if not gateway_auth_ok:
            raise RuntimeError(
                f"OmniRoute gateway {_LOCAL_GATEWAY_HOST} rejected BASIC_API_KEY or "
                f"BASIC_MODEL ({basic_model!r}) on chat preflight — fix .env.test"
            )
    else:
        if not probe_llm_api_key(basic_url, basic_key, basic_model):
            raise RuntimeError(
                f"LIVE E2E BASIC_MODEL chat preflight failed for {basic_model!r} at "
                f"{basic_url!r} — model may be retired or BASIC_API_KEY rejected; fix .env.test"
            )
        if lite_model != basic_model and not probe_llm_api_key(lite_url, lite_key, lite_model):
            raise RuntimeError(
                f"LIVE E2E LITE_MODEL chat preflight failed for {lite_model!r} at "
                f"{lite_url!r} — model may be retired or LITE_API_KEY rejected; fix .env.test"
            )

    return ResolvedE2ELlmEndpoints(
        basic_base_url=basic_url,
        basic_model=basic_model,
        basic_api_key=basic_key,
        lite_base_url=lite_url,
        lite_model=lite_model,
        lite_api_key=lite_key,
    )


def strip_provider_prefix(model: str) -> str:
    if "/" not in model:
        return model
    return model.split("/", 1)[1]


def infer_provider_id(model: str) -> str:
    if "/" in model:
        return model.split("/", 1)[0]
    return "minimax"


def upsert_provider(
    providers: list[dict[str, object]],
    *,
    provider_id: str,
    model_id: str,
    api_url: str,
    api_key: str,
    merge_models: bool = False,
) -> list[dict[str, object]]:
    entry = {
        "id": provider_id,
        "name": provider_id,
        "apiUrl": api_url.rstrip("/"),
        "apiKeys": [{"key": api_key, "isActive": True}],
        "enabledModels": [model_id],
        "availableModels": [model_id],
        "providerType": "minimax" if provider_id == "minimax" else "openai",
        "isEnabled": True,
        "enabled": True,
    }
    merged: list[dict[str, object]] = []
    replaced = False
    for item in providers:
        if not isinstance(item, dict):
            continue
        if str(item.get("id")) == provider_id:
            if merge_models:
                enabled = item.get("enabledModels")
                available = item.get("availableModels")
                enabled_models = (
                    list(enabled) + [model_id] if isinstance(enabled, list) and model_id not in enabled else [model_id]
                )
                available_models = (
                    list(available) + [model_id]
                    if isinstance(available, list) and model_id not in available
                    else list(enabled_models)
                )
                entry = {
                    **entry,
                    "enabledModels": enabled_models,
                    "availableModels": available_models,
                }
            merged.append(entry)
            replaced = True
        else:
            merged.append(item)
    if not replaced:
        merged.append(entry)
    return merged


def build_e2e_model_selection(*, use_lite: bool = True) -> dict[str, object]:
    """Model selection for LIVE agent-stream using gateway preflight."""
    from tests.api.agent.utils import _normalize_model_id

    endpoints = resolve_e2e_llm_endpoints()
    raw_model = endpoints.lite_model if use_lite else endpoints.basic_model
    base_url = endpoints.lite_base_url if use_lite else endpoints.basic_base_url
    return {
        "providerId": infer_provider_id(raw_model),
        "model": _normalize_model_id(raw_model),
        "baseUrl": base_url,
    }


def seed_live_e2e_providers(api_url: str) -> ResolvedE2ELlmEndpoints:
    """Seed WebUI providers/defaultModelConfig for LIVE SHPOIB with working LLM endpoints; the run's log names the models."""
    from cdp_chat.support import fetch_config_value, put_config_value

    endpoints = resolve_e2e_llm_endpoints()
    print(f"E2E_LIVE_MODELS: basic={endpoints.basic_model} lite={endpoints.lite_model}", flush=True)
    basic_provider_id = infer_provider_id(endpoints.basic_model)
    lite_provider_id = infer_provider_id(endpoints.lite_model)
    basic_model_id = strip_provider_prefix(endpoints.basic_model)
    lite_model_id = strip_provider_prefix(endpoints.lite_model)

    current = fetch_config_value("providers", api_url=api_url)
    provider_list = current.get("providers")
    providers = provider_list if isinstance(provider_list, list) else []
    providers = upsert_provider(
        [p for p in providers if isinstance(p, dict)],
        provider_id=basic_provider_id,
        model_id=basic_model_id,
        api_url=endpoints.basic_base_url,
        api_key=endpoints.basic_api_key,
    )
    providers = upsert_provider(
        providers,
        provider_id=lite_provider_id,
        model_id=lite_model_id,
        api_url=endpoints.lite_base_url,
        api_key=endpoints.lite_api_key,
        merge_models=True,
    )

    dmc = dict(current.get("defaultModelConfig") or {})
    base_primary = {"providerId": basic_provider_id, "model": basic_model_id}
    lite_primary = {"providerId": lite_provider_id, "model": lite_model_id}
    dmc["baseModel"] = {
        "primary": base_primary,
        "fallback": dict(lite_primary),
        "temperature": 0.7,
        "modelKwargs": {},
    }
    dmc["liteModel"] = {
        "primary": dict(lite_primary),
        "fallback": dict(base_primary),
        "temperature": 0.7,
    }

    merged: dict[str, object] = {
        **current,
        "providers": providers,
        "defaultModelConfig": dmc,
        "customModelInfo": current.get("customModelInfo") or {},
    }
    _remember_provider_config_for_restore(current, api_url=api_url)
    put_config_value("providers", merged, api_url=api_url)
    return endpoints


# ---------------------------------------------------------------------------
# Restore the developer's own provider config after the E2E lane finished.
#
# The LIVE Chrome E2E lane runs against the shared dev backend and has to own
# the default model (live-agent tests send no modelSelection). Without a restore
# the developer's own providers (including their API keys) stay replaced by the
# E2E endpoints, and the local instance ends up with no usable model at all.
#
# The snapshot is reference-counted: the first seeding process snapshots the
# current config, every seeding process counts in, and the last one out restores
# it. Parallel E2E lanes therefore keep the seeded config until the last of them
# exits.
# ---------------------------------------------------------------------------


def _snapshot_path(api_url: str) -> Path:
    """Snapshot file for one runtime; a shared state dir keeps one file per backend.

    The api_url is hashed into the file name so that a lane seeding an isolated runtime and a lane
    seeding the shared backend never share (and overwrite) one snapshot file.
    """
    state_dir = Path(os.environ.get("MYRM_DATA_DIR", _SHARED_DEV_DATA_DIR)).expanduser()
    digest = hashlib.sha256(api_url.strip().encode()).hexdigest()[:12]
    return state_dir / f"{_SNAPSHOT_FILE_NAME}.{digest}"


def _read_snapshot(path: Path) -> dict[str, object] | None:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _write_snapshot(path: Path, value: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False, suffix=".tmp") as handle:
        json.dump(value, handle, ensure_ascii=False)
        temp_path = Path(handle.name)
    temp_path.replace(path)


def _remember_provider_config_for_restore(current: dict[str, object], *, api_url: str) -> None:
    """Snapshot the current provider config (first writer wins) and count this process in."""
    path = _snapshot_path(api_url)
    snapshot = _read_snapshot(path)
    if snapshot is None:
        snapshot = {
            "api_url": api_url,
            "holders": 0,
            "providers": current,
        }
    snapshot["holders"] = int(snapshot.get("holders") or 0) + 1
    _write_snapshot(path, snapshot)
    atexit.register(_release_provider_config_restore, str(path))


def _release_provider_config_restore(path_str: str) -> None:
    """Count this process out; the last one out restores the developer's config."""
    path = Path(path_str)
    snapshot = _read_snapshot(path)
    if snapshot is None:
        return
    holders = int(snapshot.get("holders") or 0) - 1
    if holders > 0:
        snapshot["holders"] = holders
        _write_snapshot(path, snapshot)
        return

    api_url = str(snapshot.get("api_url") or "")
    providers = snapshot.get("providers")
    if isinstance(providers, dict) and api_url:
        try:
            from cdp_chat.support import put_config_value

            put_config_value("providers", providers, api_url=api_url)
        except Exception:  # noqa: BLE001 - restore is best effort, never fail the lane
            pass
    try:
        path.unlink()
    except OSError:
        pass


def restore_provider_config(api_url: str) -> bool:
    """Restore the snapshotted provider config now (used by explicit teardown paths)."""
    path = _snapshot_path(api_url)
    snapshot = _read_snapshot(path)
    if snapshot is None:
        return False
    providers = snapshot.get("providers")
    if not isinstance(providers, dict):
        return False
    from cdp_chat.support import put_config_value

    put_config_value("providers", providers, api_url=api_url)
    try:
        path.unlink()
    except OSError:
        pass
    return True
