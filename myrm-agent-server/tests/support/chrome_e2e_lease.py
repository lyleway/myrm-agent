"""@input: tests.support.chrome_e2e_policy / chrome_e2e_epoch (POS: marker policy and epoch gate), tests.support.e2e_runtime_guard (POS: lease validation and heartbeat), tests.support.e2e_fixture_stamps (POS: fixture wall-clock stamps)
@output: chrome_e2e_item_runtime(), require_live_e2e_lease(), build_e2e_resource_ledger()
@pos: [T] The per-item runtime and the live-lease guard of a formal chrome_e2e item: a PRIVATE item gets its own backend, every formal item holds the wave lease (healing a stale one, checking Chrome attach health, heartbeating) from before its first side effect until after its last. conftest.py registers the autouse fixtures that delegate here.
"""

from __future__ import annotations

import os
import sys
import uuid
from collections.abc import Iterator
from contextlib import nullcontext

import pytest

from tests.support.chrome_e2e_epoch import e2e_dev_lib_path, epoch_drift_entry_skip_if_shared
from tests.support.chrome_e2e_policy import SERVER_ROOT, chrome_e2e_profile, is_formal_chrome_e2e
from tests.support.e2e_fixture_stamps import FixtureStamps
from tests.support.e2e_runtime_guard import (
    E2EResourceLedger,
    assert_e2e_runtime_unchanged,
    e2e_lease_heartbeat_loop,
    require_e2e_runtime_lease,
)


def chrome_e2e_item_runtime(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[object | None]:
    """Give every PRIVATE Chrome item an isolated per-item Backend."""
    profile = chrome_e2e_profile(request.node)
    if profile is None:
        yield None
        return
    execution_mode, _access_scope, workload = profile
    private_runtime = execution_mode == "PRIVATE"
    if (
        not private_runtime
        or os.environ.get("MYRM_E2E_ISOLATED", "").strip() == "1"
        or os.environ.get("MYRM_E2E_PRIVATE_BACKEND", "").strip() == "1"
    ):
        yield None
        return

    from tests.support.e2e_runtime_guard import reap_chrome_e2e_session_hygiene

    reap_chrome_e2e_session_hygiene()
    require_e2e_runtime_lease()
    dev_infra = SERVER_ROOT.parents[1] / "scripts/dev"
    if str(dev_infra) not in sys.path:
        sys.path.insert(0, str(dev_infra))
    from e2e_core.orchestrator import begin_bootstrap_phase
    from e2e_session_runtime.snapshot import write_session_snapshot

    begin_bootstrap_phase(phase_label=request.node.name)
    write_session_snapshot(
        current_node=request.node.nodeid,
        phase="bootstrap",
    )
    from chrome_e2e_runtime import start_chrome_e2e_runtime

    runtime_lane = "READ" if workload == "STANDARD" else "LIVE_AGENT"
    runtime = start_chrome_e2e_runtime(
        request.node.nodeid,
        backend_only=True,
        lane=runtime_lane,
    )
    for key, value in runtime.environment.items():
        monkeypatch.setenv(key, value)
    print(
        "CHROME_E2E_RUNTIME: "
        f"item={request.node.name} runtime={runtime.runtime_id} "
        f"api={runtime.api_base} ui={runtime.environment.get('E2E_UI_BASE', '')} "
        f"startup={runtime.startup_seconds:.2f}s"
    )
    try:
        yield runtime
    finally:
        try:
            runtime.close()
        except RuntimeError as exc:
            print(f"CHROME_E2E_RUNTIME_CLOSE_WARN: {exc}", flush=True)


def require_live_e2e_lease(
    request: pytest.FixtureRequest,
    item_runtime: object | None,
) -> Iterator[None]:
    """Fail live E2E before side effects when Wave ownership is missing or drifts."""
    if not is_formal_chrome_e2e(request):
        yield
        return
    from tests.support.e2e_runtime_guard import (
        _heal_stale_e2e_lease,
        assert_chrome_attach_health,
        reap_chrome_e2e_session_hygiene,
    )

    stamps = FixtureStamps()
    stamps.mark("entry")
    runtime_cell_id: str | None = None
    _release_runtime_cell = None
    try:
        from e2e_core.runtime_cell import allocate_runtime_cell, release_runtime_cell

        runtime_cell = allocate_runtime_cell()
        runtime_cell_id = runtime_cell.cell_id
        _release_runtime_cell = release_runtime_cell
    except ImportError:
        pass
    stamps.mark("cell")

    try:
        epoch_drift_entry_skip_if_shared(request)
        stamps.mark("epoch_skip")
        reap_chrome_e2e_session_hygiene()
        stamps.mark("reap")
        heal_branch = _heal_stale_e2e_lease()
        stamps.mark("heal")
        print(f"E2E_LEASE_HEAL: branch={heal_branch}", flush=True)
        lease = require_e2e_runtime_lease()
        stamps.mark("lease")

        dev_infra = SERVER_ROOT.parents[1] / "scripts/dev"
        if str(dev_infra) not in sys.path:
            sys.path.insert(0, str(dev_infra))
        from dev_gate.contract import chrome_e2e_skips_attach_health_reprobe

        try:
            # Item runtimes already run chrome-e2e-preflight with attach checks on their env.
            skip_attach_reprobe = chrome_e2e_skips_attach_health_reprobe(
                chrome_attach=os.environ.get("MYRM_CHROME_E2E_ATTACH", "").strip() == "1",
                api_only=os.environ.get("MYRM_E2E_API_ONLY", "").strip() == "1",
            )
            if item_runtime is None and not skip_attach_reprobe:
                assert_chrome_attach_health()
            elif skip_attach_reprobe:
                print(
                    "MYRM_TEST: skip attach health reprobe (bootstrap verified)",
                    flush=True,
                )
        except RuntimeError as exc:
            pytest.fail(str(exc))
        stamps.mark("health")
        from e2e_core.orchestrator import begin_bootstrap_phase

        stamps.mark("orchestrator_import")
        begin_bootstrap_phase(phase_label=request.node.name)
        stamps.mark("phase")
        stamps.emit()
        from e2e_session_runtime.snapshot import write_session_snapshot

        write_session_snapshot(
            current_node=request.node.nodeid,
            phase="bootstrap",
        )
        reap_chrome_e2e_session_hygiene()
        namespace = f"pytest-{request.node.name}-{uuid.uuid4().hex}"
        os.environ["MYRM_E2E_LEDGER_NAMESPACE"] = namespace
        with nullcontext():
            from e2e_core.shared_ui_session import (
                E2E_SEARCH_POLICY_ENV,
                prime_search_policy_env,
            )

            prime_search_policy_env(request.node)
            lib = e2e_dev_lib_path()
            if str(lib) not in sys.path:
                sys.path.insert(0, str(lib))
            from e2e_session_runtime.lifecycle import begin_bootstrap_phase

            begin_bootstrap_phase(phase_label="page_open_pending")
            write_session_snapshot(
                current_node=request.node.nodeid,
                phase="bootstrap",
            )
            try:
                with e2e_lease_heartbeat_loop():
                    yield
                    reap_chrome_e2e_session_hygiene()
            finally:
                os.environ.pop(E2E_SEARCH_POLICY_ENV, None)
        assert_e2e_runtime_unchanged(lease)
    finally:
        if runtime_cell_id and _release_runtime_cell is not None:
            _release_runtime_cell(runtime_cell_id)


def build_e2e_resource_ledger(request: pytest.FixtureRequest) -> E2EResourceLedger:
    """Register resources created by one live E2E for lease-owned cleanup."""
    if not is_formal_chrome_e2e(request):
        raise RuntimeError("E2E_LEDGER_REQUIRED: fixture is only valid for e2e tests")
    lease = require_e2e_runtime_lease()
    namespace = os.environ.get("MYRM_E2E_LEDGER_NAMESPACE", "").strip()
    if not namespace:
        namespace = f"pytest-{request.node.name}-{uuid.uuid4().hex}"
        os.environ["MYRM_E2E_LEDGER_NAMESPACE"] = namespace
    return E2EResourceLedger(
        lease_id=lease.lease_id,
        namespace=namespace,
        ephemeral_runtime=os.environ.get("MYRM_E2E_PRIVATE_BACKEND", "").strip() == "1",
    )
