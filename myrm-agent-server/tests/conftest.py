from __future__ import annotations

import asyncio
import atexit
import fcntl
import logging
import os
import shutil
import sys
import tempfile
from collections.abc import Coroutine, Generator, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import TypeVar

from tests.support.checkout_imports import assert_imported_from, put_first_on_path

_SERVER_ROOT = Path(__file__).resolve().parent.parent
_HARNESS_SRC = _SERVER_ROOT.parent / "myrm-agent-harness" / "src"
_DEV_LIB = _SERVER_ROOT.parent / "scripts" / "dev" / "lib"

# Dev-stack libraries (e2e_core, dev_gate, ...) must be importable before any tests.support module. The harness is
# put last, so it is first on the path and wins over a copy the environment or an install supplies.
put_first_on_path(str(_DEV_LIB))
if _HARNESS_SRC.is_dir():
    put_first_on_path(str(_HARNESS_SRC))


def _isolate_test_data_dir() -> None:
    """Point tests at a temp data dir so they can never open the real ``~/.myrm``.

    E2E suites override ``MYRM_DATA_DIR`` per test; every other suite inherits one
    temp root per pytest process. This also keeps the server's data-dir lock away
    from a developer's running WebUI/desktop instance.
    """
    real_dir = (Path.home() / ".myrm").resolve()
    configured = os.environ.get("MYRM_DATA_DIR")
    if not configured or Path(configured).expanduser().resolve() == real_dir:
        created = tempfile.mkdtemp(prefix="myrm-test-data-")
        os.environ["MYRM_DATA_DIR"] = created
        # The process that made the directory removes it, so repeated runs do not pile up in the temp root.
        atexit.register(shutil.rmtree, created, ignore_errors=True)
    if not os.environ.get("MYRM_DEV_STATE_DIR"):
        os.environ["MYRM_DEV_STATE_DIR"] = str(Path(os.environ["MYRM_DATA_DIR"]) / "state")


_isolate_test_data_dir()

# Shared fixtures re-exported to every suite. pytest 9 requires pytest_plugins at the
# top-level conftest only; the referenced modules define explicit-request fixtures
# (db_session/fts_db), an artifact-upsert autouse mock that is inert for tests that
# never touch the artifact pipeline, and autouse resets of the process-wide singletons
# tests mutate (event bus history, agent gateway drain, task metrics registry, settings
# singleton, the harness's registry of tracked background tasks), and the aiosqlite worker
# and stop that keep a connection usable after the loop that queried it closed and let two
# closers of one connection both return, the in-memory credential store that skill
# availability tests store provider and OAuth credentials in, and the stand-in ``claude`` with
# the agents that delegate to it (explicit-request fixtures; the application is imported when
# a test asks for them), and a stored kanban board (the same).
# The first eight are plain support modules: a conftest that is also listed here is
# registered twice, and a run targeting its directory aborts.
pytest_plugins = (
    "tests.support.chat_db_fixtures",
    "tests.support.artifact_upsert_fixture",
    "tests.support.process_state_isolation",
    "tests.support.aiosqlite_surviving_worker",
    "tests.support.skill_credential_store",
    "tests.support.delegating_claude",
    "tests.support.kanban_board_fixture",
    "tests.api.agent.conftest",
)

# coverage/pytest-cov patches imports before mcp.types builds RootModel generics.
import pluggy
import pydantic.root_model  # noqa: F401
import pytest
from blockbuster import BlockBuster
from dotenv import load_dotenv

from tests.support.chrome_e2e_epoch import chrome_e2e_epoch_pin, release_session_epoch_pin_holders
from tests.support.chrome_e2e_lease import build_e2e_resource_ledger, chrome_e2e_item_runtime, require_live_e2e_lease
from tests.support.chrome_e2e_policy import (
    E2E_TEST_ROOT,
    apply_chrome_e2e_lane_timeout,
    chrome_e2e_profile,
    chrome_e2e_timeout_failure,
    item_path,
)
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.test_secrets import TestSecrets, apply_test_secrets_to_environ, load_test_secrets

_logger = logging.getLogger(__name__)
_T = TypeVar("_T")
_TESTS_ROOT = Path(__file__).resolve().parent
_INTEGRATION_TEST_ROOT = _TESTS_ROOT / "integration"
_LIFECYCLE_TEST_ROOT = _TESTS_ROOT / "lifecycle"


def _prepend_monorepo_pythonpath() -> None:
    """Prefer monorepo harness src over stale .venv site-packages (batch/skill tests)."""
    candidates = (
        _HARNESS_SRC,
        _SERVER_ROOT / "src",
    )
    extra = [str(path) for path in candidates if path.is_dir()]
    if not extra:
        return
    prefix = os.pathsep.join(extra)
    existing = os.environ.get("PYTHONPATH", "")
    os.environ["PYTHONPATH"] = f"{prefix}{os.pathsep}{existing}" if existing else prefix
    for path in reversed(extra):
        put_first_on_path(path)


_prepend_monorepo_pythonpath()
assert_imported_from({"app": _SERVER_ROOT, "myrm_agent_harness": _HARNESS_SRC})

# 1) Process-level .env  2) [T] test secrets via structured loader (not raw load_dotenv)
load_dotenv(_SERVER_ROOT / ".env", override=False)
apply_test_secrets_to_environ(overwrite=False)

# Setup isolated workspace - runs at import time
_temp_workspace = tempfile.mkdtemp(prefix=f"myrm_test_{os.getpid()}_")
with suppress(OSError):
    (Path(_temp_workspace) / ".metadata_never_index").touch()
os.environ["MYRM_DATA_DIR"] = _temp_workspace

# Align SQLite write-lock wait with the dev stack (scripts/dev/dev-stack.sh
# injects SQLITE_BUSY_TIMEOUT_MS=15000). The 3000ms default is too short for
# tests that genuinely contend on the shared SQLite file (e.g. concurrent
# permanent-delete tests), producing "database is locked" flakes.
os.environ.setdefault("SQLITE_BUSY_TIMEOUT_MS", "15000")

# The Labs-only memory routers (see the MYRM_MEMORY_LABS block in app/api/memory/router.py) are mounted at import time
# only when this flag is on; the API suites under tests/api/memory exercise them, so default it on before app import.
os.environ.setdefault("MYRM_MEMORY_LABS", "1")


def _cleanup_temp_workspace() -> None:
    try:
        shutil.rmtree(_temp_workspace, ignore_errors=True)
    except Exception:
        pass


atexit.register(_cleanup_temp_workspace)


def _cleanup_browser_child_processes() -> None:
    try:
        from tests.support.browser_process_cleanup import (
            terminate_browser_processes_in_tree,
        )

        terminate_browser_processes_in_tree(os.getpid())
    except Exception as exc:
        _logger.warning("Failed to cleanup browser child processes: %s", exc)


atexit.register(_cleanup_browser_child_processes)


def _run_async_teardown(coro: Coroutine[object, object, _T]) -> _T:
    try:
        return asyncio.run(coro)
    except RuntimeError:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()


async def _shutdown_test_session_resources_async() -> None:
    from app.core.memory.adapters.setup import shutdown_cached_memory_managers
    from app.platform_utils import reset_database_engine

    await shutdown_cached_memory_managers()
    await reset_database_engine()


def _shutdown_test_session_resources() -> None:
    """Release session-scoped DB engine and cached memory managers."""
    try:
        _run_async_teardown(_shutdown_test_session_resources_async())
    except Exception as exc:
        _logger.warning("Failed to shutdown test session resources: %s", exc)


@pytest.hookimpl(specname="pytest_runtest_makereport", hookwrapper=True)
def pytest_runtest_makereport_signoff(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pluggy.Result[pytest.TestReport], None]:
    """Release DB/MCP hygiene when a formal chrome_e2e item hits pytest-timeout."""
    outcome = yield
    rep = outcome.get_result()
    if not chrome_e2e_timeout_failure(item, rep):
        return
    from tests.support.e2e_runtime_guard import reap_chrome_e2e_session_hygiene

    _logger.warning(
        "Chrome E2E timeout hygiene for %s (%s): reaping session resources",
        item.nodeid,
        rep.when,
    )
    try:
        reap_chrome_e2e_session_hygiene()
    except Exception as exc:
        _logger.warning("Failed to reap chrome E2E session hygiene after timeout: %s", exc)
    try:
        _shutdown_test_session_resources()
    except Exception as exc:
        _logger.warning("Failed to shutdown test session resources after timeout: %s", exc)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Align benchmark markers with the default memory-safe suite filter."""
    for item in items:
        if item.get_closest_marker("benchmark") is not None and item.get_closest_marker("performance") is None:
            item.add_marker(pytest.mark.performance)
        if item.get_closest_marker("chrome_e2e") is not None:
            chrome_e2e_profile(item)
            apply_chrome_e2e_lane_timeout(item)


def _needs_browser_singleton_reset(request: pytest.FixtureRequest) -> bool:
    """Return whether a test may touch the GlobalBrowserPool singleton."""
    test_path = item_path(request).resolve()
    if test_path.is_relative_to(_INTEGRATION_TEST_ROOT):
        return True
    if test_path.is_relative_to(E2E_TEST_ROOT):
        return True
    if test_path.is_relative_to(_LIFECYCLE_TEST_ROOT):
        return True
    if request.node.get_closest_marker("integration") is not None:
        return True
    return request.node.get_closest_marker("e2e") is not None or request.node.get_closest_marker("chrome_e2e") is not None


@pytest.fixture(scope="session")
def test_secrets() -> TestSecrets:
    """Session-scoped [T] secrets fixture for new tests."""
    return load_test_secrets()


# Ensure schema is created since TestClient bypasses lifespan
_INIT_DB_LOCK = Path(tempfile.gettempdir()) / "myrm-server-pytest-init-db.lock"
_LIVE_CHROME_E2E_LANES = frozenset({"READ", "LIVE_AGENT", "RESOURCE_WRITE", "GLOBAL_WRITE"})


@pytest.fixture(scope="session", autouse=True)
def init_test_database() -> None:
    """Initialize database schema for isolated test DBs."""
    # Formal chrome_e2e runs against the live server stack; parallel pytest
    # processes must not race init_database() on the shared SQLite file.
    if os.environ.get("MYRM_E2E_LANE", "").strip() in _LIVE_CHROME_E2E_LANES:
        return

    if os.environ.get("MYRM_SKIP_INIT_DB", "").strip() == "1":
        return

    from app.database.connection import init_database

    _INIT_DB_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with _INIT_DB_LOCK.open("w", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            _run_async_teardown(init_database())
        except Exception as e:
            print(f"Warning: init_database failed: {e}")
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    from app.services.chat.compact.compression_streak import (
        register_chat_compression_streak_store,
    )

    register_chat_compression_streak_store()


@pytest.fixture(scope="session", autouse=True)
def _register_server_integration_write_patterns_for_tests() -> None:
    """Mirror main.py startup: register shell integration write patterns for tests."""
    from app.core.security.integration_write_patterns import (
        register_server_integration_write_patterns,
    )

    register_server_integration_write_patterns()


# ---------------------------------------------------------------------------
# Blocking-IO runtime detection (blockbuster)
# ---------------------------------------------------------------------------

_SCANNED_MODULES: tuple[str, ...] = ("app",)

_BLOCKING_IO_TEST_ROOT = Path(__file__).resolve().parent / "blocking_io"


@contextmanager
def _blocking_io_gate_ctx() -> Iterator[BlockBuster]:
    """Activate blockbuster scoped to server business code only."""
    bb = BlockBuster(scanned_modules=list(_SCANNED_MODULES))
    try:
        bb.activate()
        yield bb
    finally:
        bb.deactivate()


@pytest.fixture
def blocking_io_gate() -> Iterator[BlockBuster]:
    """Fixture that activates blockbuster for a single test."""
    with _blocking_io_gate_ctx() as bb:
        yield bb


@pytest.fixture(autouse=True)
def _reset_global_browser_pool_after_test(
    request: pytest.FixtureRequest,
) -> Iterator[None]:
    """Shut down harness GlobalBrowserPool after browser-related tests.

    TestClient bypasses app lifespan, so Chromium instances otherwise accumulate
    for the lifetime of each xdist worker process. Scoped to integration/e2e
    paths to avoid async fixture overhead on the full default suite.
    """
    yield
    if not _needs_browser_singleton_reset(request):
        return

    try:
        from myrm_agent_harness.toolkits.browser.pool import (
            shutdown_global_browser_pool,
        )

        with suppress(Exception):
            _run_async_teardown(shutdown_global_browser_pool())
    except Exception as exc:
        _logger.warning("Failed to reset GlobalBrowserPool after test: %s", exc)


def _reset_subagent_checkpointer_if_loaded() -> None:
    module = sys.modules.get("myrm_agent_harness.agent.sub_agents.checkpointer")
    if module is not None:
        module.reset_subagent_checkpointer()


_OAUTH_STATE_REGISTRIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "app.services.agent.oauth_refresher",
        ("_refresh_locks", "_reauth_emitted_at", "_rejected_refresh_tokens", "_retry_not_before"),
    ),
    ("app.services.agent.backends.mcp_oauth_store", ("_refresh_locks", "_retry_not_before")),
    ("app.services.agent.provider_oauth_tokens", ("_issued_tokens",)),
)


def _clear_oauth_token_state() -> None:
    for module_name, registry_names in _OAUTH_STATE_REGISTRIES:
        module = sys.modules.get(module_name)
        if module is not None:
            for registry_name in registry_names:
                getattr(module, registry_name).clear()


@pytest.fixture(autouse=True)
def _isolate_oauth_token_state() -> Iterator[None]:
    """Forget OAuth refresh bookkeeping between tests.

    Failure memory, reauth dedup and per-issuer locks are keyed by issuer name,
    which tests reuse with different fake credentials; a rejection recorded by
    one test must not short-circuit the refresh another test exercises.
    """
    _clear_oauth_token_state()
    yield
    _clear_oauth_token_state()


# Modules whose attempt counter (`_guard`) lives for the whole process and is keyed by client address.
_ATTEMPT_GUARD_MODULES = (
    "app.core.security.share.share_attempt_guard",
    "app.remote_access.e2ee.handshake_limit",
)


@pytest.fixture(autouse=True)
def _isolate_attempt_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test with empty share-password failure and E2EE handshake counts.

    Share failures are keyed by share token and client address, handshakes by client address alone; tests mint
    identical tokens within the same second and always call from the same test client, so one test's wrong guesses
    or handshakes would lock the next one out.
    """
    for name in _ATTEMPT_GUARD_MODULES:
        module = sys.modules.get(name)
        if module is not None:
            monkeypatch.setattr(module, "_guard", module._new_guard())


@pytest.fixture(autouse=True)
def _isolate_subagent_checkpointer() -> Iterator[None]:
    """Give every test its own sub-agent checkpointer.

    The process-wide sqlite saver binds an ``asyncio.Lock`` and an aiosqlite worker thread to the event
    loop of the test that first used it. Each test runs on a fresh loop, so a survivor makes later tests
    fail with "bound to a different event loop".
    """
    _reset_subagent_checkpointer_if_loaded()
    yield
    _reset_subagent_checkpointer_if_loaded()


@pytest.fixture(autouse=True)
def _chrome_e2e_epoch_pin(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[None]:
    """Pin epoch-matched API for SHARED LIVE NAMESPACE_WRITE without private ADMIT (P0-DGR-6)."""
    yield from chrome_e2e_epoch_pin(request, monkeypatch)


@pytest.fixture(autouse=True)
def _chrome_e2e_item_runtime(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[object | None]:
    """Give every PRIVATE Chrome item an isolated per-item Backend."""
    yield from chrome_e2e_item_runtime(request, monkeypatch)


@pytest.fixture(autouse=True)
def _require_live_e2e_lease(
    request: pytest.FixtureRequest,
    _chrome_e2e_epoch_pin: None,
    _chrome_e2e_item_runtime: object | None,
) -> Iterator[None]:
    """Fail live E2E before side effects when Wave ownership is missing or drifts."""
    yield from require_live_e2e_lease(request, _chrome_e2e_item_runtime)


@pytest.fixture
def e2e_resource_ledger(request: pytest.FixtureRequest) -> E2EResourceLedger:
    """Register resources created by one live E2E for lease-owned cleanup."""
    return build_e2e_resource_ledger(request)


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Session cleanup on abort."""
    del session, exitstatus
    release_session_epoch_pin_holders()
    _cleanup_browser_child_processes()
    _shutdown_test_session_resources()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item: pytest.Item) -> Iterator[None]:
    """Auto-gate tests under tests/blocking_io/ with blockbuster.

    Uses ``pytest_runtest_call`` (not ``pytest_runtest_protocol``) so
    session-scoped fixtures like ``init_test_database`` run outside the
    blockbuster gate.
    """
    item_path = Path(item.path).resolve()
    if not item_path.is_relative_to(_BLOCKING_IO_TEST_ROOT):
        yield
        return

    if item.get_closest_marker("allow_blocking_io") is not None:
        yield
        return

    with _blocking_io_gate_ctx():
        yield
