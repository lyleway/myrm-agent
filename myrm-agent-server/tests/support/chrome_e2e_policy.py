"""@input: dev_gate.contract (POS: Chrome E2E lane and pytest-timeout floor SSOT), e2e_core.profile_contract (POS: Chrome E2E profile contract SSOT)
@output: SERVER_ROOT, E2E_TEST_ROOT, is_formal_chrome_e2e(), item_path(), chrome_e2e_profile(), apply_chrome_e2e_lane_timeout(), chrome_e2e_timeout_failure()
@pos: [T] What the chrome_e2e marker means for one collected item: formal-lane detection, the validated (execution_mode, access_scope, workload) profile and the per-lane pytest-timeout cap. The conftest hooks and the other chrome_e2e_* support modules call it.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from dev_gate.contract import (
    chrome_e2e_pytest_timeout_floor,
    chrome_e2e_session_lane_from_profile,
)
from e2e_core.profile_contract import (
    CHROME_E2E_MAX_TIMEOUT_SEC,
    CHROME_E2E_TIMEOUT_EXCEED_ALLOWLIST,
    EXCLUSIVE_BACKEND_CEILING,
    PRIVATE_REASONS,
    UNSUPPORTED_PRIVATE_REASONS,
    is_allowed_exclusive_backend_test,
)

SERVER_ROOT = Path(__file__).resolve().parents[2]
E2E_TEST_ROOT = SERVER_ROOT / "tests" / "e2e"
_CHROME_PROFILE_FIELDS = frozenset({"execution_mode", "access_scope", "workload"})
_CHROME_PROFILE_OPTIONAL_FIELDS = frozenset({"private_reason"})
_CHROME_PROFILE_ALLOWED_FIELDS = _CHROME_PROFILE_FIELDS | _CHROME_PROFILE_OPTIONAL_FIELDS


def is_formal_chrome_e2e(item_or_request: pytest.Item | pytest.FixtureRequest) -> bool:
    if isinstance(item_or_request, pytest.Item):
        node = item_or_request
    elif hasattr(item_or_request, "node"):
        node = item_or_request.node
    else:
        return False
    if not isinstance(node, pytest.Item):
        return False
    if node.get_closest_marker("chrome_e2e") is not None:
        return True
    if node.get_closest_marker("e2e") is None:
        return False
    return item_path(node).resolve().is_relative_to(E2E_TEST_ROOT)


def item_path(node: pytest.Item | pytest.FixtureRequest) -> Path:
    """Filesystem path of a collected item.

    pytest 9 removed ``fspath``; ``path`` is the supported accessor since pytest 7.
    """
    path = getattr(node, "path", None)
    if path is not None:
        return Path(str(path))
    return Path(str(getattr(node, "fspath", "")))


def chrome_e2e_timeout_failure(item: pytest.Item, rep: pytest.TestReport) -> bool:
    if item.get_closest_marker("chrome_e2e") is None:
        return False
    if not rep.failed:
        return False
    if rep.when not in {"call", "setup", "teardown"}:
        return False
    longrepr = str(rep.longrepr or "").lower()
    return "timeout" in longrepr or "timed out" in longrepr


def _chrome_e2e_marker_joined_argv(item: pytest.Item) -> str:
    parts: list[str] = []
    for marker in item.iter_markers():
        if marker.name == "chrome_e2e":
            workload = str(marker.kwargs.get("workload", "")).strip().upper()
            if workload:
                parts.append(f"workload={workload}")
        elif marker.name == "chrome_e2e_signoff_batch":
            parts.append(marker.name)
            body_sec = marker.kwargs.get("body_sec")
            if body_sec is not None:
                parts.append(f"body_sec={int(body_sec)}")
        else:
            parts.append(marker.name)
    return " ".join(parts)


def _chrome_e2e_lane_timeout_sec(item: pytest.Item) -> int | None:
    marker = item.get_closest_marker("chrome_e2e")
    if marker is None:
        return None
    profile = chrome_e2e_profile(item)
    if profile is None:
        return None
    _execution_mode, access_scope, workload = profile
    lane = chrome_e2e_session_lane_from_profile(
        access_scope=access_scope,
        workload=workload,
    )
    return chrome_e2e_pytest_timeout_floor(lane, _chrome_e2e_marker_joined_argv(item))


def chrome_e2e_profile(
    item: pytest.Item,
) -> tuple[str, str, str] | None:
    marker = item.get_closest_marker("chrome_e2e")
    if marker is None:
        return None
    fields = frozenset(marker.kwargs)
    missing = sorted(_CHROME_PROFILE_FIELDS - fields)
    unknown = sorted(fields - _CHROME_PROFILE_ALLOWED_FIELDS)
    if missing or unknown:
        raise pytest.UsageError(
            "CHROME_E2E_PROFILE_INVALID: "
            f"node={item.nodeid} missing={','.join(missing) or '-'} "
            f"unknown={','.join(unknown) or '-'}"
        )
    execution_mode = str(marker.kwargs["execution_mode"]).strip().upper()
    access_scope = str(marker.kwargs["access_scope"]).strip().upper()
    workload = str(marker.kwargs["workload"]).strip().upper()
    private_reason_raw = marker.kwargs.get("private_reason")
    private_reason = str(private_reason_raw).strip() if private_reason_raw is not None else None
    if execution_mode not in {"SHARED", "PRIVATE"}:
        raise pytest.UsageError(f"CHROME_E2E_PROFILE_INVALID: node={item.nodeid} execution_mode={execution_mode!r}")
    if access_scope not in {"READ", "NAMESPACE_WRITE", "GLOBAL_WRITE"}:
        raise pytest.UsageError(f"CHROME_E2E_PROFILE_INVALID: node={item.nodeid} access_scope={access_scope!r}")
    if workload not in {"STANDARD", "LIVE", "DESKTOP"}:
        raise pytest.UsageError(f"CHROME_E2E_PROFILE_INVALID: node={item.nodeid} workload={workload!r}")
    if execution_mode == "SHARED" and access_scope == "GLOBAL_WRITE":
        raise pytest.UsageError(f"CHROME_E2E_PROFILE_UNSAFE: node={item.nodeid} SHARED+GLOBAL_WRITE is forbidden")
    if execution_mode == "PRIVATE":
        if not private_reason:
            raise pytest.UsageError(
                "CHROME_E2E_PROFILE_INVALID: "
                f"node={item.nodeid} PRIVATE requires private_reason "
                f"(one of {', '.join(sorted(PRIVATE_REASONS))})"
            )
        if private_reason in UNSUPPORTED_PRIVATE_REASONS:
            raise pytest.UsageError(
                "CHROME_E2E_PROFILE_UNSUPPORTED: "
                f"node={item.nodeid} {private_reason} is not a PRIVATE mode; "
                "the product uses one Browser Orchestrator Chrome with isolated "
                "contexts. Use fault_injection for daemon/process failure probes."
            )
        if private_reason not in PRIVATE_REASONS:
            raise pytest.UsageError(f"CHROME_E2E_PROFILE_INVALID: node={item.nodeid} private_reason={private_reason!r}")
        if private_reason == "global_write_non_namespace" and access_scope != "GLOBAL_WRITE":
            raise pytest.UsageError(
                "CHROME_E2E_PROFILE_SEMANTIC: "
                f"node={item.nodeid} private_reason=global_write_non_namespace "
                f"requires access_scope=GLOBAL_WRITE, got {access_scope!r}"
            )
        if private_reason == "exclusive_backend":
            file_name = item_path(item).name
            func_name = str(getattr(item, "originalname", None) or item.name)
            if not is_allowed_exclusive_backend_test(file_name, func_name):
                raise pytest.UsageError(
                    "CHROME_E2E_PROFILE_RATCHET: "
                    f"node={item.nodeid} declares private_reason='exclusive_backend' "
                    f"outside EXCLUSIVE_BACKEND_EVIDENCE_MANIFEST (ceiling={EXCLUSIVE_BACKEND_CEILING}); "
                    "prefer execution_mode='SHARED' with namespace isolation"
                )
    elif private_reason is not None:
        raise pytest.UsageError(f"CHROME_E2E_PROFILE_INVALID: node={item.nodeid} private_reason only applies to PRIVATE")
    return execution_mode, access_scope, workload


def apply_chrome_e2e_lane_timeout(item: pytest.Item) -> None:
    file_name = item_path(item).name
    if file_name not in CHROME_E2E_TIMEOUT_EXCEED_ALLOWLIST:
        for marker in item.own_markers:
            if marker.name == "timeout" and marker.args:
                raw_sec = marker.args[0]
                if isinstance(raw_sec, int | float) and int(raw_sec) > CHROME_E2E_MAX_TIMEOUT_SEC:
                    raise pytest.UsageError(
                        "CHROME_E2E_TIMEOUT_EXCEEDS_SSOT: "
                        f"node={item.nodeid} timeout={int(raw_sec)}s exceeds "
                        f"{CHROME_E2E_MAX_TIMEOUT_SEC}s SSOT"
                    )
    floor = _chrome_e2e_lane_timeout_sec(item)
    if floor is None:
        return
    # always cap chrome_e2e to lane floor; per-item marks must not exceed SSOT.
    item.own_markers = [marker for marker in item.own_markers if marker.name != "timeout"]
    item.add_marker(pytest.mark.timeout(floor))
