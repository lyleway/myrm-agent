"""@input: urllib (stdlib), tests.support.test_secrets::TestSecrets (POS: [T] secrets loader), tests.support.e2e_provider_restore::remember_provider_config_for_restore (POS: [T] developer config snapshot)
@output: ResolvedE2ELlmEndpoints, resolve_e2e_llm_endpoints(), probe_openai_compatible_base(), probe_llm_api_key(), upsert_provider(), infer_provider_id(), strip_provider_prefix(), seed_offline_default_model()
@pos: [T] Shared LIVE Chrome E2E provider-seed SSOT — single upsert + LLM endpoint resolve with OmniRoute gateway preflight (fail-fast on a misconfigured gateway; a run that names no model takes DEFAULT_E2E_MODEL).
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from tests.support.e2e_provider_restore import remember_provider_config_for_restore
from tests.support.test_secrets import TestSecrets, effective_test_secrets

NONEXISTENT_MODEL_ID = "__e2e_nonexistent_model__"
_LOCAL_GATEWAY_HOST = "localhost:20128"
# The no-auth provider the offline seed selects: its default model resolves without a credential.
_OFFLINE_PROVIDER_ID = "ollama"
_OFFLINE_MODEL_ID = "e2e-offline"
# A free upstream behind a gateway needs 3 to 18 seconds for a one-word prompt on a loaded host. A refused key or a retired
# model is answered at once, so a long wait only turns a slow answer into a pass and never hides a refusal.
_CHAT_PROBE_TIMEOUT_SEC = 30.0


def _config_object(value: object) -> dict[str, object]:
    """Copy a config sub-object for editing; a missing or non-object value starts empty."""
    return dict(value) if isinstance(value, dict) else {}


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

    dmc = _config_object(current.get("defaultModelConfig"))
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
    remember_provider_config_for_restore(current, api_url=api_url)
    put_config_value("providers", merged, api_url=api_url)
    return endpoints


def seed_offline_default_model(api_url: str) -> None:
    """Make the default model resolve for a chat that is attached to and never sent to.

    The chat bridge attaches only once a default model resolves, and a read-only chat test needs no live
    endpoint. The seeded provider is no-auth, so the selection resolves without a credential. A fresh runtime
    holds an empty provider config, and the page would write keyless defaults over it, so the selection is
    seeded explicitly. The previous config is restored at process exit.
    """
    from cdp_chat.support import fetch_config_value, put_config_value

    current = fetch_config_value("providers", api_url=api_url)
    provider_list = current.get("providers")
    providers = [p for p in provider_list if isinstance(p, dict)] if isinstance(provider_list, list) else []
    selection = {"providerId": _OFFLINE_PROVIDER_ID, "model": _OFFLINE_MODEL_ID}
    dmc = _config_object(current.get("defaultModelConfig"))
    dmc["baseModel"] = {"primary": selection, "fallback": selection, "temperature": 0.7, "modelKwargs": {}}
    dmc["liteModel"] = {"primary": selection, "fallback": selection, "temperature": 0.7}
    merged: dict[str, object] = {
        **current,
        "providers": providers,
        "defaultModelConfig": dmc,
        "customModelInfo": current.get("customModelInfo") or {},
    }
    remember_provider_config_for_restore(current, api_url=api_url)
    put_config_value("providers", merged, api_url=api_url)
