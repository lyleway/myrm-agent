"""Bound-model three-state availability and catalog deprecation checker for agent readiness (R11).

[INPUT]
- myrm_agent_harness.toolkits.llms.catalog::is_deprecated, model_info (POS: R2/R7 provider-scoped catalog truth)
- app.services.agent.moa_preset_resolver::iter_all_reference_selections, moa_overlay_from_engine_params (POS: MoA bindings)
- app.services.agent.profile.profile_resolver::ResolvedAgentProfile (POS: agent bound selections)
- .models::AgentReadinessItem, BoundModelAvailability, ReadinessCode, ReadinessLevel (POS: wire contract)

[OUTPUT]
- BoundModelCheckResult: strict three-state availability (`available` | `unavailable` | `probe_failed`) + deprecation flag
- evaluate_bound_model_state: pure evaluator for a single `(provider_id, model)` binding
- check_bound_models_lifecycle: readiness dimension findings for bound agent / default models

[POS]
Read-only bound-model lifecycle checker invoked by `readiness/resolver.py::_check_model`.
Strict invariant: network/discovery/probe failures map to `probe_failed` (never false `unavailable` or `deprecated`);
only catalog/metadata entries explicitly marked deprecated emit `MODEL_DEPRECATED`; never mutates user bindings.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Final
from urllib.parse import quote

from myrm_agent_harness.toolkits.llms.catalog import is_deprecated, model_info

from app.services.agent.moa_preset_resolver import (
    iter_all_reference_selections,
    moa_overlay_from_engine_params,
)
from app.services.agent.profile.profile_resolver import ResolvedAgentProfile

from .models import AgentReadinessItem, BoundModelAvailability, ReadinessCode, ReadinessLevel

_LOCAL_NO_AUTH_PROVIDERS: Final[frozenset[str]] = frozenset({"ollama", "lm_studio"})

_AGENT_BOUND_SLOTS: Final[tuple[tuple[str, str, bool], ...]] = (
    ("providerId", "model", True),
    ("fallbackProviderId", "fallbackModel", False),
    ("safetyFallbackProviderId", "safetyFallbackModel", False),
    ("lightProviderId", "lightModel", False),
    ("reasoningProviderId", "reasoningModel", False),
)


@dataclass(frozen=True, slots=True)
class BoundModelCheckResult:
    """Strict three-state lifecycle evaluation for one `(provider_id, model)` binding."""

    provider_id: str
    model: str
    availability: BoundModelAvailability
    deprecated: bool = False
    reason: str = ""


def _provider_rows_by_id(providers_dict: Mapping[str, object] | None) -> dict[str, Mapping[str, object]]:
    if not isinstance(providers_dict, Mapping):
        return {}
    raw_list = providers_dict.get("providers")
    if not isinstance(raw_list, list):
        return {}
    rows: dict[str, Mapping[str, object]] = {}
    for entry in raw_list:
        if isinstance(entry, Mapping):
            pid = entry.get("id")
            if isinstance(pid, str) and pid.strip():
                rows[pid.strip()] = entry
    return rows


def _discovery_state_for_provider(
    providers_dict: Mapping[str, object] | None,
    provider_id: str,
    provider_row: Mapping[str, object] | None,
) -> tuple[bool, str | None]:
    """Return `(is_probe_failed, error_detail)` from cached R3/R8 discovery state."""
    if isinstance(provider_row, Mapping):
        if provider_row.get("stale") is True or provider_row.get("probeFailed") is True or provider_row.get("probe_failed") is True:
            err = provider_row.get("lastRefreshError") or provider_row.get("probeError")
            return True, str(err) if err else "discovery_stale"
        err = provider_row.get("lastRefreshError")
        if isinstance(err, str) and err.strip():
            return True, err.strip()
    if isinstance(providers_dict, Mapping):
        raw_states = providers_dict.get("discoveryState") or providers_dict.get("providerDiscoveryState")
        if isinstance(raw_states, Mapping):
            state = raw_states.get(provider_id)
            if isinstance(state, Mapping):
                if state.get("stale") is True or state.get("probeFailed") is True or state.get("probe_failed") is True:
                    err = state.get("lastRefreshError") or state.get("error")
                    return True, str(err) if err else "discovery_stale"
                err = state.get("lastRefreshError")
                if isinstance(err, str) and err.strip():
                    return True, err.strip()
    return False, None


def _provider_has_usable_auth(provider_id: str, row: Mapping[str, object]) -> bool:
    if provider_id.lower() in _LOCAL_NO_AUTH_PROVIDERS:
        return True
    if row.get("oauthConnected") is True or bool(row.get("_oauthToken")):
        return True
    raw_keys = row.get("apiKeys")
    if isinstance(raw_keys, list):
        for entry in raw_keys:
            if not isinstance(entry, Mapping) or not entry.get("isActive"):
                continue
            key_str = entry.get("key")
            if (isinstance(key_str, str) and key_str.strip()) or entry.get("redacted") is True or entry.get("hasKey") is True:
                return True
    api_url = row.get("apiUrl")
    if row.get("providerType") == "openai-like" and isinstance(api_url, str):
        lower_url = api_url.lower()
        if any(host in lower_url for host in ("localhost", "127.0.0.1", "[::1]", ".local")):
            return True
    return False


def evaluate_bound_model_state(
    provider_id: str,
    model: str,
    providers_dict: Mapping[str, object] | None,
    *,
    today: date | None = None,
) -> BoundModelCheckResult:
    """Evaluate one bound `(provider_id, model)` into strict 3-state availability + explicit deprecation."""
    rows = _provider_rows_by_id(providers_dict)
    row = rows.get(provider_id)

    probe_failed, probe_err = _discovery_state_for_provider(providers_dict, provider_id, row)
    if probe_failed:
        return BoundModelCheckResult(
            provider_id=provider_id,
            model=model,
            availability="probe_failed",
            deprecated=False,
            reason=probe_err or "provider_probe_failed",
        )

    if row is None:
        return BoundModelCheckResult(
            provider_id=provider_id,
            model=model,
            availability="unavailable",
            deprecated=False,
            reason="provider_missing",
        )
    if row.get("isEnabled") is False:
        return BoundModelCheckResult(
            provider_id=provider_id,
            model=model,
            availability="unavailable",
            deprecated=False,
            reason="provider_disabled",
        )
    if not _provider_has_usable_auth(provider_id, row):
        return BoundModelCheckResult(
            provider_id=provider_id,
            model=model,
            availability="unavailable",
            deprecated=False,
            reason="provider_no_auth",
        )

    raw_enabled = row.get("enabledModels")
    if isinstance(raw_enabled, list) and raw_enabled:
        enabled_set = {str(m).strip() for m in raw_enabled if isinstance(m, str) and m.strip()}
        if model not in enabled_set:
            return BoundModelCheckResult(
                provider_id=provider_id,
                model=model,
                availability="unavailable",
                deprecated=False,
                reason="model_not_enabled",
            )

    # Provider is reachable and enabled; check R2/R7 provider-scoped catalog truth for explicit deprecation only.
    catalog_entry = model_info(model, provider_id)
    if catalog_entry is not None and is_deprecated(catalog_entry, today=today):
        return BoundModelCheckResult(
            provider_id=provider_id,
            model=model,
            availability="available",
            deprecated=True,
            reason="model_deprecated",
        )

    return BoundModelCheckResult(
        provider_id=provider_id,
        model=model,
        availability="available",
        deprecated=False,
        reason="ok",
    )


def _extract_profile_model_bindings(
    profile: ResolvedAgentProfile,
    providers_dict: Mapping[str, object] | None,
) -> list[tuple[str, str, bool]]:
    """Collect `(provider_id, model, is_primary)` bindings for an agent (or its inherited global default)."""
    bindings: list[tuple[str, str, bool]] = []
    seen: set[tuple[str, str]] = set()

    def _add(pid: object, model: object, is_primary: bool) -> None:
        if not isinstance(pid, str) or not isinstance(model, str):
            return
        p_clean = pid.strip()
        m_clean = model.strip()
        if not p_clean or not m_clean or p_clean == "auto":
            return
        key = (p_clean, m_clean)
        if key in seen:
            return
        seen.add(key)
        bindings.append((p_clean, m_clean, is_primary))

    ms = profile.model_selection
    if isinstance(ms, Mapping):
        for pid_key, model_key, is_primary in _AGENT_BOUND_SLOTS:
            _add(ms.get(pid_key), ms.get(model_key), is_primary)

    overlay = moa_overlay_from_engine_params(profile.engine_params)
    if overlay is not None:
        for ref in iter_all_reference_selections(overlay):
            _add(ref.get("providerId"), ref.get("model"), False)

    if not bindings and isinstance(providers_dict, Mapping):
        dmc = providers_dict.get("defaultModelConfig")
        if isinstance(dmc, Mapping):
            base = dmc.get("baseModel")
            if isinstance(base, Mapping):
                primary = base.get("primary")
                if isinstance(primary, Mapping):
                    _add(primary.get("providerId"), primary.get("model"), True)

    return bindings


def _migration_settings_path(provider_id: str) -> str:
    return f"/settings/models?provider={quote(provider_id, safe='')}"


def check_bound_models_lifecycle(
    profile: ResolvedAgentProfile,
    providers_dict: Mapping[str, object] | None,
    *,
    today: date | None = None,
) -> list[AgentReadinessItem]:
    """Produce readiness items for deprecated, unavailable, or probe-failed bound models (zero auto-rebinding)."""
    bindings = _extract_profile_model_bindings(profile, providers_dict)
    if not bindings:
        return []

    probe_failed_models: list[str] = []
    unavailable_models: list[str] = []
    unavailable_has_primary = False
    deprecated_models: list[str] = []
    first_deprecated_provider: str | None = None
    first_unavailable_provider: str | None = None
    first_probe_failed_provider: str | None = None

    for provider_id, model, is_primary in bindings:
        state = evaluate_bound_model_state(provider_id, model, providers_dict, today=today)
        if state.availability == "probe_failed":
            probe_failed_models.append(model)
            first_probe_failed_provider = first_probe_failed_provider or provider_id
        elif state.availability == "unavailable":
            unavailable_models.append(model)
            unavailable_has_primary = unavailable_has_primary or is_primary
            first_unavailable_provider = first_unavailable_provider or provider_id
        elif state.deprecated:
            deprecated_models.append(model)
            first_deprecated_provider = first_deprecated_provider or provider_id

    items: list[AgentReadinessItem] = []
    if unavailable_models:
        items.append(
            AgentReadinessItem(
                dimension="model",
                level=ReadinessLevel.BLOCKED if unavailable_has_primary else ReadinessLevel.WARNING,
                code=ReadinessCode.MODEL_UNAVAILABLE,
                reason=f"Bound model unavailable: {', '.join(unavailable_models[:3])}",
                next_action="Migrate or choose an available model in Settings",
                settings_path=_migration_settings_path(first_unavailable_provider or ""),
                names=tuple(unavailable_models),
                count=len(unavailable_models),
                availability="unavailable",
            )
        )
    if deprecated_models:
        items.append(
            AgentReadinessItem(
                dimension="model",
                level=ReadinessLevel.WARNING,
                code=ReadinessCode.MODEL_DEPRECATED,
                reason=f"Bound model deprecated: {', '.join(deprecated_models[:3])}",
                next_action="Migrate to a supported model in Settings",
                settings_path=_migration_settings_path(first_deprecated_provider or ""),
                names=tuple(deprecated_models),
                count=len(deprecated_models),
                availability="available",
            )
        )
    if probe_failed_models:
        items.append(
            AgentReadinessItem(
                dimension="model",
                level=ReadinessLevel.WARNING,
                code=ReadinessCode.MODEL_PROBE_FAILED,
                reason=f"Model availability could not be verified: {', '.join(probe_failed_models[:3])}",
                next_action="Retry provider connection check in Settings",
                settings_path=_migration_settings_path(first_probe_failed_provider or ""),
                names=tuple(probe_failed_models),
                count=len(probe_failed_models),
                availability="probe_failed",
            )
        )
    return items
