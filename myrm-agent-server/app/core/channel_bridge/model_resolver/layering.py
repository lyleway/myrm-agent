"""Layered model metadata lookup shared across server enrichment and pricing.

[INPUT]
- myrm_agent_harness.api.config::ModelIdentity (POS: canonical provider_id/raw_model identity)

[OUTPUT]
- normalize_endpoint_url: credential-free canonical endpoint URL for observation binding
- make_discovered_model_key: canonical ``providerId::normalizedApiUrl::model`` lookup key
- is_legacy_empty_api_shell: identifies legacy ``source=='api'`` all-false empty shells
- lookup_layered_model_info: resolves user override, endpoint observation, and non-empty legacy api layers

[POS]
Server-side mirror of frontend ``store/config/modelInfoLayering.ts``. Keeps user overrides
(``customModelInfo``) and endpoint observations (``discoveredModelInfo`` bound to normalized
base URL) physically separated while gracefully ignoring legacy all-false ``source=='api'`` shells.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from myrm_agent_harness.api.config import ModelIdentity

_BOOLEAN_CAPABILITY_KEYS: tuple[str, ...] = (
    "supports_vision",
    "supports_function_calling",
    "supports_reasoning",
    "supports_audio_input",
    "supports_video_input",
)

_NUMERIC_COST_KEYS: tuple[str, ...] = (
    "input_cost_per_million",
    "output_cost_per_million",
    "cache_read_cost_per_million",
    "cache_write_cost_per_million",
)


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or value <= 0:
        return None
    return int(value)


def _non_negative_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    coerced = float(value)
    if not math.isfinite(coerced) or coerced < 0.0:
        return None
    return 0.0 if coerced == 0.0 else coerced


def normalize_endpoint_url(raw_url: str | None) -> str:
    """Normalize an endpoint URL while stripping credentials, query strings, fragments, and default ports."""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return ""
    parsed = urlsplit(cleaned)
    if parsed.scheme and parsed.hostname:
        scheme = parsed.scheme.lower()
        hostname = parsed.hostname.lower()
        try:
            port_num = parsed.port
        except ValueError:
            port_num = None
        is_default = (scheme == "http" and port_num == 80) or (scheme == "https" and port_num == 443)
        host_part = f"[{hostname}]" if ":" in hostname else hostname
        port_part = f":{port_num}" if port_num is not None and not is_default else ""
        path_part = parsed.path.rstrip("/")
        return f"{scheme}://{host_part}{port_part}{path_part}"
    return cleaned.split("#", 1)[0].split("?", 1)[0].rstrip("/").lower()


def make_discovered_model_key(provider_id: str, api_url: str | None, model: str) -> str:
    """Build the canonical ``providerId::normalizedApiUrl::model`` observation key."""
    return f"{provider_id.strip()}::{normalize_endpoint_url(api_url)}::{model.strip()}"


def is_legacy_empty_api_shell(record: Mapping[str, object] | None) -> bool:
    """True only for old ``source == 'api'`` all-false empty shells without numeric values, true flags, or params."""
    if not isinstance(record, Mapping) or record.get("source") != "api":
        return False
    if _positive_int(record.get("max_input_tokens")) is not None:
        return False
    if _positive_int(record.get("max_output_tokens")) is not None:
        return False
    for key in _NUMERIC_COST_KEYS:
        if _non_negative_number(record.get(key)) is not None:
            return False
    for key in _BOOLEAN_CAPABILITY_KEYS:
        if record.get(key) is True:
            return False
    temp = record.get("temperature")
    if not isinstance(temp, bool) and isinstance(temp, (int, float)) and math.isfinite(temp):
        return False
    extra = record.get("extraParams")
    if isinstance(extra, Mapping) and len(extra) > 0:
        return False
    return True


def _resolve_provider_api_url(
    providers_dict: Mapping[str, object] | None,
    provider_id: str | None,
    explicit_base_url: str | None,
) -> str:
    if explicit_base_url and explicit_base_url.strip():
        return normalize_endpoint_url(explicit_base_url)
    if not providers_dict or not provider_id:
        return ""
    raw_providers = providers_dict.get("providers")
    if not isinstance(raw_providers, list):
        return ""
    for row in raw_providers:
        if not isinstance(row, Mapping):
            continue
        if str(row.get("id", "")).strip() == provider_id:
            url = row.get("_oauthBaseUrl") or row.get("apiUrl") or row.get("baseURL")
            if isinstance(url, str) and url.strip():
                return normalize_endpoint_url(url)
    return ""


def _lookup_raw_custom_record(
    model: str,
    providers_dict: Mapping[str, object] | None,
    identity: ModelIdentity | None,
) -> dict[str, object] | None:
    if not isinstance(providers_dict, Mapping):
        return None
    custom_info = providers_dict.get("customModelInfo")
    if not isinstance(custom_info, Mapping):
        return None

    lookup_key = identity.qualified_id if identity is not None else model
    direct = custom_info.get(lookup_key)
    if isinstance(direct, dict):
        return direct
    if identity is None and "/" not in model:
        qualified_openai = custom_info.get(f"openai/{model}")
        if isinstance(qualified_openai, dict):
            return qualified_openai
    return None


def _lookup_discovered_record(
    model: str,
    providers_dict: Mapping[str, object] | None,
    *,
    identity: ModelIdentity | None,
    base_url: str | None,
) -> dict[str, object] | None:
    if not isinstance(providers_dict, Mapping):
        return None
    discovered = providers_dict.get("discoveredModelInfo")
    if not isinstance(discovered, Mapping):
        return None

    if identity is not None and identity.provider_id:
        provider_id = identity.provider_id
        raw_model = identity.raw_model
    elif "/" in model:
        provider_id, raw_model = model.split("/", 1)
    else:
        return None

    normalized_url = _resolve_provider_api_url(providers_dict, provider_id, base_url)
    if not normalized_url:
        return None

    direct_key = make_discovered_model_key(provider_id, normalized_url, raw_model)
    entry = discovered.get(direct_key)
    if isinstance(entry, dict) and normalize_endpoint_url(str(entry.get("apiUrl") or "")) == normalized_url:
        return entry
    return None


@dataclass(frozen=True, slots=True)
class LayeredModelRecords:
    """Physically separated metadata layers for one (provider_id, base_url, raw_model)."""

    user_override: dict[str, object] | None = None
    discovered: dict[str, object] | None = None
    legacy_api: dict[str, object] | None = None

    @property
    def discovered_window(self) -> int | None:
        if not self.discovered:
            return None
        return _positive_int(self.discovered.get("max_input_tokens")) or _positive_int(
            self.discovered.get("total_context_tokens")
        )

    @property
    def discovered_is_hard_limit(self) -> bool:
        return bool(self.discovered and self.discovered.get("is_hard_limit") is True)

    def effective_window(self) -> int | None:
        """Return confirmed local/endpoint window (`user > discovered`, bounded by confirmed hard cap)."""
        user_win = _positive_int(self.user_override.get("max_input_tokens")) if self.user_override else None
        disc_win = self.discovered_window
        if user_win is not None:
            if self.discovered_is_hard_limit and disc_win is not None:
                return min(user_win, disc_win)
            return user_win
        return disc_win

    def legacy_api_window(self) -> int | None:
        return _positive_int(self.legacy_api.get("max_input_tokens")) if self.legacy_api else None

    def effective_max_output_tokens(self) -> int | None:
        """Return confirmed output ceiling override (`user > discovered`)."""
        user_out = _positive_int(self.user_override.get("max_output_tokens")) if self.user_override else None
        if user_out is not None:
            return user_out
        if self.discovered:
            return _positive_int(self.discovered.get("max_output_tokens"))
        return None

    def legacy_api_max_output_tokens(self) -> int | None:
        return _positive_int(self.legacy_api.get("max_output_tokens")) if self.legacy_api else None

    def effective_boolean(self, field: str) -> bool | None:
        """Return explicit boolean from `user > discovered` (omitting None; legacy_api checked after catalog)."""
        if self.user_override is not None and isinstance(self.user_override.get(field), bool):
            return bool(self.user_override[field])
        if self.discovered is not None and isinstance(self.discovered.get(field), bool):
            return bool(self.discovered[field])
        return None

    def legacy_api_boolean(self, field: str) -> bool | None:
        if self.legacy_api is not None and isinstance(self.legacy_api.get(field), bool):
            return bool(self.legacy_api[field])
        return None


def lookup_layered_model_info(
    model: str,
    providers_dict: Mapping[str, object] | None,
    *,
    identity: ModelIdentity | None = None,
    base_url: str | None = None,
) -> LayeredModelRecords:
    """Resolve user override, endpoint observation, and weak non-empty legacy api layers."""
    raw_custom = _lookup_raw_custom_record(model, providers_dict, identity)
    user_override: dict[str, object] | None = None
    legacy_api: dict[str, object] | None = None
    if raw_custom is not None:
        if raw_custom.get("source") == "api":
            if not is_legacy_empty_api_shell(raw_custom):
                legacy_api = raw_custom
        else:
            user_override = raw_custom

    discovered = _lookup_discovered_record(model, providers_dict, identity=identity, base_url=base_url)
    return LayeredModelRecords(
        user_override=user_override,
        discovered=discovered,
        legacy_api=legacy_api,
    )
