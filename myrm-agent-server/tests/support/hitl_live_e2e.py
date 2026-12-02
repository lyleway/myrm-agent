"""Shared HITL pin + probe helpers for LIVE chrome / HTTP E2E."""

from __future__ import annotations

import time

from cdp_chat.support import (
    _pin_hitl_on_api_with_retry,
    ensure_e2e_hitl_mode,
    ensure_e2e_onboarding_complete,
    fetch_config_value,
    put_config_value,
    shared_hot_e2e_api_base,
)


def hitl_probe(api_url: str) -> dict[str, object]:
    from cdp_chat.support import _e2e_api_get_json

    probe = _e2e_api_get_json(
        f"{api_url.rstrip('/')}/api/v1/security/allowlist/test/hitl-probe",
        timeout_sec=15.0,
    )
    return probe if isinstance(probe, dict) else {}


def pin_and_verify_hitl_mode(api_url: str) -> None:
    """Pin global securityConfig to ASK mode and verify via test-only hitl-probe."""
    ensure_e2e_hitl_mode(api_url=api_url)
    targets: list[str] = [api_url.rstrip("/")]
    shared = shared_hot_e2e_api_base()
    if shared not in targets:
        targets.append(shared)
    for target in targets:
        ensure_e2e_onboarding_complete(api_url=target)
        cfg = fetch_config_value("securityConfig", api_url=target)
        if cfg.get("yoloModeEnabled") or cfg.get("yolo_mode_enabled"):
            raise AssertionError(f"LIVE E2E requires YOLO off on {target}; got {cfg!r}")
        if int(cfg.get("approvalTimeoutSeconds") or cfg.get("approval_timeout_seconds") or 0) < 300:
            raise AssertionError(f"LIVE E2E requires approval timeout >= 300s on {target}; got {cfg!r}")
        probe = hitl_probe(target)
        if probe.get("yolo") or probe.get("expects_ask") is not True:
            raise AssertionError(f"LIVE E2E HITL probe failed on {target}: {probe!r}; cfg={cfg!r}")


def pin_private_hitl_mode(api_url: str) -> None:
    """Turn YOLO off on one probe's own backend only and verify it with the test-only hitl-probe.

    The shared dev backend's config stays untouched (``pin_and_verify_hitl_mode`` pins both).
    """
    _pin_hitl_on_api_with_retry(api_url)
    probe = hitl_probe(api_url)
    assert not probe.get("yolo") and probe.get("expects_ask") is True, f"HITL not pinned on {api_url}: {probe!r}"


def enable_private_auto_review(
    api_url: str, *, review_model: str | None = None, review_timeout_seconds: float | None = None
) -> None:
    """Turn auto mode's security reviewer back on, on one probe's own backend only.

    ``pin_private_hitl_mode`` turns it off so every command asks; call this after it for a probe whose commands the reviewer
    must judge. YOLO stays off, so a command the reviewer does not allow still asks a person.

    ``review_model`` (routed ``provider/model``, as the Smart Guard step saves it) gives the reviewer a model of its own and
    ``review_timeout_seconds`` sets the budget one verdict gets. Both are written on every call, None meaning the product's
    default (the user's own model, the default budget), so a probe never inherits what an earlier probe left on the backend.
    """
    current = fetch_config_value("securityConfig", api_url=api_url)
    wanted: dict[str, object] = {
        "autoModeEnabled": True,
        "autoReviewModel": review_model,
        "autoReviewTimeoutSeconds": review_timeout_seconds,
    }
    put_config_value("securityConfig", {**current, **wanted}, api_url=api_url)
    persisted = fetch_config_value("securityConfig", api_url=api_url)
    assert not persisted.get("yoloModeEnabled"), persisted
    for key, value in wanted.items():
        assert persisted.get(key) == value, (key, persisted)


def pin_private_yolo_mode(api_url: str) -> None:
    """Switch YOLO on for one probe's own backend only, as a user does in the security settings, and verify it with the hitl-probe.

    The shared dev backend's config stays untouched (``ensure_e2e_yolo_mode`` pins both).
    """
    now = time.time()
    put_config_value(
        "securityConfig",
        {
            **fetch_config_value("securityConfig", api_url=api_url),
            "yoloModeEnabled": True,
            "yoloModeEnabledAt": now,
            "yoloModeTimeout": None,
            "yolo_mode_enabled": True,
            "yolo_mode_enabled_at": now,
            "yolo_mode_timeout": None,
        },
        api_url=api_url,
    )
    probe = hitl_probe(api_url)
    assert probe.get("yolo") and probe.get("yolo_active"), f"YOLO not switched on for {api_url}: {probe!r}"


def set_private_approval_timeout(api_url: str, seconds: int, behavior: str = "deny") -> None:
    """Shorten how long an unanswered approval card waits and say what the expiry does ("deny" or "allow").

    Applies to the probe's own backend only (pin_and_verify_hitl_mode wants 300 s on the shared one).
    """
    current = fetch_config_value("securityConfig", api_url=api_url)
    put_config_value(
        "securityConfig",
        {
            **current,
            "approvalTimeoutSeconds": seconds,
            "approval_timeout_seconds": seconds,
            "approvalTimeoutBehavior": behavior,
        },
        api_url=api_url,
    )
    persisted = fetch_config_value("securityConfig", api_url=api_url)
    assert persisted.get("approvalTimeoutSeconds") == seconds, persisted
    assert persisted.get("approvalTimeoutBehavior") == behavior, persisted
