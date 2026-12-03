"""@input: tests.support.chrome_e2e_policy (POS: chrome_e2e marker policy), e2e_core.epoch_delivery_plane / e2e_core.epoch_backend_pool (POS: epoch pin SSOT)
@output: e2e_dev_lib_path(), epoch_drift_entry_skip_if_shared(), chrome_e2e_epoch_pin(), release_session_epoch_pin_holders()
@pos: [T] Epoch alignment of a formal chrome_e2e item with the shared backend: the entry gate that skips under drift, the epoch pin that gives a SHARED LIVE NAMESPACE_WRITE item its own epoch-matched API, and the release of the pinned backends at session end. conftest.py registers the fixtures that delegate here.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.support.chrome_e2e_policy import SERVER_ROOT, chrome_e2e_profile, is_formal_chrome_e2e


def e2e_dev_lib_path() -> Path:
    return SERVER_ROOT.parents[1] / "scripts" / "dev" / "lib"


def epoch_drift_entry_skip_if_shared(request: pytest.FixtureRequest) -> None:
    """Layer-1 entry gate: skip SHARED tests immediately when epoch drift is active.

    Prevents lease acquisition under epoch mismatch, breaking the deadlock cycle
    where held leases block system restart which would resolve the epoch drift.

    P0-DGR-6: SHARED+NAMESPACE_WRITE uses EpochPin instead of skip.
    """
    if os.environ.get("MYRM_E2E_EPOCH_DRIFT_GUARD_DISABLE", "").strip() == "1":
        return
    # Full isolated owns its own API/UI epoch; never gate it against shared backend.
    if os.environ.get("MYRM_E2E_FULL_ISOLATED", "").strip() == "1":
        return
    dev_lib = e2e_dev_lib_path()
    if str(dev_lib) not in sys.path:
        sys.path.insert(0, str(dev_lib))
    try:
        from e2e_core.epoch_delivery_plane import epoch_pin_active
    except ImportError:
        epoch_pin_active = (  # noqa: E731
            lambda: os.environ.get("MYRM_E2E_EPOCH_PIN", "").strip() == "1"
        )
    if epoch_pin_active():
        return
    # signoff + desktop soak queue via ADMIT — never pytest.skip here.
    if os.environ.get("E2E_SIGNOFF", "").strip() == "1":
        return
    if os.environ.get("MYRM_E2E_DESKTOP_SOAK", "").strip() == "1":
        return
    profile = chrome_e2e_profile(request.node)
    if profile is None:
        return
    execution_mode, access_scope, _workload = profile
    if execution_mode == "PRIVATE":
        return

    dev_lib = e2e_dev_lib_path()
    if str(dev_lib) not in sys.path:
        sys.path.insert(0, str(dev_lib))
    try:
        from e2e_core.api_verify import resolve_e2e_api_context

        ctx = resolve_e2e_api_context(retry_after_apply=False)
    except Exception:
        return

    if ctx.epoch_match or not ctx.blocked:
        return

    pytest.skip(
        f"epoch drift entry gate: shared backend epoch mismatch "
        f"(blocked={ctx.blocked_reason!r}). "
        f"Skipping to avoid lease acquisition under drift — "
        f"system will auto-restart once all leases are released."
    )


_SESSION_EPOCH_PIN_RUNTIMES: set[str] = set()
_SESSION_EPOCH_PIN_SKIP_DETAIL: list[str] = []


def release_session_epoch_pin_holders() -> None:
    if not _SESSION_EPOCH_PIN_RUNTIMES:
        return
    try:
        from e2e_core.epoch_backend_pool import release_epoch_backend_holder
        from e2e_core.verify_backend_seed import _isolated_registry_root

        root = _isolated_registry_root()
        for runtime_id in list(_SESSION_EPOCH_PIN_RUNTIMES):
            release_epoch_backend_holder(
                isolated_root=root,
                runtime_id=runtime_id,
            )
    except Exception:
        pass
    finally:
        _SESSION_EPOCH_PIN_RUNTIMES.clear()


def chrome_e2e_epoch_pin(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[None]:
    """Pin epoch-matched API for SHARED LIVE NAMESPACE_WRITE without private ADMIT (P0-DGR-6)."""
    if not is_formal_chrome_e2e(request):
        yield
        return
    # A full isolated runtime already exports its own API; pinning a second
    # verify-api backend here would make the UI fetch the wrong port.
    if os.environ.get("MYRM_E2E_FULL_ISOLATED", "").strip() == "1":
        yield
        return
    profile = chrome_e2e_profile(request.node)
    if profile is None:
        yield
        return
    dev_lib = e2e_dev_lib_path()
    if str(dev_lib) not in sys.path:
        sys.path.insert(0, str(dev_lib))
    try:
        from e2e_core.epoch_delivery_plane import (
            apply_epoch_pin_for_shared_live,
            evaluate_epoch_pin_eligibility,
        )
    except ImportError:
        yield
        return
    decision = evaluate_epoch_pin_eligibility(
        execution_mode=profile[0],
        access_scope=profile[1],
        workload=profile[2],
    )
    if not decision.eligible:
        yield
        return
    if _SESSION_EPOCH_PIN_SKIP_DETAIL:
        pytest.skip(
            f"E2E_EPOCH_PIN_DEFER_SKIP: no epoch-matched backend available; heal then retry: {_SESSION_EPOCH_PIN_SKIP_DETAIL[0]}"
        )
    monorepo = SERVER_ROOT.parents[1]
    outcome = apply_epoch_pin_for_shared_live(
        monorepo=monorepo,
        node_id=request.node.nodeid,
        workload=profile[2],
    )
    _EPOCH_PIN_DEFER_DETAILS = frozenset(
        {
            "shared_epoch_aligned",
        }
    )
    if not outcome.applied:
        if outcome.detail not in _EPOCH_PIN_DEFER_DETAILS and not outcome.detail.startswith(
            "verify_seed_failed_no_aligned_backend:"
        ):
            pytest.fail(f"E2E_EPOCH_PIN_FAILED: node={request.node.nodeid} detail={outcome.detail!r}")
        if outcome.detail.startswith("verify_seed_failed_no_aligned_backend:"):
            _SESSION_EPOCH_PIN_SKIP_DETAIL.append(outcome.detail)
            pytest.skip(f"E2E_EPOCH_PIN_DEFER_SKIP: no epoch-matched backend available; heal then retry: {outcome.detail}")
        yield
        return
    if outcome.runtime_id:
        _SESSION_EPOCH_PIN_RUNTIMES.add(outcome.runtime_id)
    for key, value in outcome.environment.items():
        os.environ[key] = value
        monkeypatch.setenv(key, value)
    print(
        "E2E_EPOCH_PIN: "
        f"api={outcome.api_base} runtime={outcome.runtime_id} "
        f"seeded={'yes' if outcome.seeded else 'no'} detail={outcome.detail}",
        flush=True,
    )
    yield
