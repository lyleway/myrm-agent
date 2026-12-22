from __future__ import annotations

import atexit
import faulthandler
import inspect
import logging
import os
import shutil
import signal
import sys
import tempfile
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

import pytest
from blockbuster import BlockBuster

logger = logging.getLogger(__name__)

pytest_plugins = [
    "tests.support.run_guard_isolation",
    "tests.support.llm_endpoint_env",
    "tests.support.chat_fence_isolation",
    "tests.support.allowlist_isolation",
    "tests.support.post_run_idle_isolation",
    "tests.support.honest_resolver",
    "tests.support.github_annotations",
]

# Run at import time to isolate harness tests as well
_temp_workspace = tempfile.mkdtemp(prefix="myrm_harness_test_")
os.environ["MYRM_DATA_DIR"] = _temp_workspace
# Tests see the default /persistent root unless one sets MYRM_PERSISTENT_ROOT itself (through monkeypatch).
os.environ.pop("MYRM_PERSISTENT_ROOT", None)
os.environ["OTEL_METRICS_EXPORTER"] = "none"
os.environ["OTEL_TRACES_EXPORTER"] = "none"

_env_test_candidates = (
    Path(__file__).resolve().parents[2] / "myrm-agent-server" / ".env.test",
    Path(__file__).resolve().parent.parent / ".env.test",
)
for _candidate in _env_test_candidates:
    if _candidate.exists():
        with suppress(ImportError):
            from dotenv import load_dotenv

            load_dotenv(_candidate, override=False)
        break


def _cleanup_temp_workspace() -> None:
    with suppress(Exception):
        shutil.rmtree(_temp_workspace, ignore_errors=True)


atexit.register(_cleanup_temp_workspace)


def _cleanup_browser_child_processes() -> None:
    from tests.support.browser_process_cleanup import terminate_browser_processes_in_tree

    with suppress(Exception):
        terminate_browser_processes_in_tree(os.getpid())


atexit.register(_cleanup_browser_child_processes)


def pytest_configure() -> None:
    """Let ``scripts/ci_stall_guard.py`` read every thread's stack from a silent pytest process.

    Runs in the pytest master and in every xdist worker. The dump goes to a duplicate of the real stderr
    taken here, while capture is suspended: fd capture points fd 2 at a temporary file for the length of
    each test, and a dump written there would be discarded with the test's output.
    """
    # A closed stderr only costs the dump; it must not fail the run.
    with suppress(OSError):
        if hasattr(signal, "SIGUSR1"):
            faulthandler.register(signal.SIGUSR1, file=os.dup(2), all_threads=True)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    _cleanup_browser_child_processes()
    with suppress(Exception):
        from myrm_agent_harness.agent.sub_agents.checkpointer import reset_subagent_checkpointer

        reset_subagent_checkpointer()


_PROCESS_DOMAIN_STATE = (
    ("myrm_agent_harness.toolkits.web_fetch.router.domain_metrics", "_global_domain_metrics_manager"),
)


def _drop_process_domain_state() -> None:
    for module_name, attribute in _PROCESS_DOMAIN_STATE:
        module = sys.modules.get(module_name)
        if module is not None:
            module.__dict__[attribute] = None


@pytest.fixture(autouse=True)
def _isolate_domain_state() -> Iterator[None]:
    """Start every test with empty process-wide domain state: the metrics manager and the tier breaker.

    Wait-strategy learning is kept per ``host:port`` for the life of the process, and loopback test
    servers draw their ports from the OS ephemeral range. Without this, a test can land on a port an
    earlier one already taught the manager about and silently take another wait path. The tier breaker
    likewise remembers which tier failed on a domain, so a crawl of a shared test host would start on a
    tier an earlier test taught it to skip. A module that was never imported holds no state, so nothing
    is imported here.
    """
    _drop_process_domain_state()
    yield
    _drop_process_domain_state()


@pytest.fixture(autouse=True)
def _isolate_skill_content_memos() -> Iterator[None]:
    """Start every test with empty skill-derivation memos.

    Scan, frontmatter and token-count results are memoized per process by the exact skill text. Without
    this, a test that asserts a warning or a derivation count sees nothing when an earlier test already
    handled the same text. A module that was never imported holds no memo, so nothing is imported here.
    """
    module = sys.modules.get("myrm_agent_harness.backends.skills._content_memo")
    if module is not None:
        module.clear_content_memos()
    yield


_BROWSER_TEST_ROOT = Path(__file__).resolve().parent / "toolkits" / "browser"
_TESTS_ROOT = Path(__file__).resolve().parent
_INTEGRATION_TEST_ROOT = _TESTS_ROOT / "integration"
_ARCHITECTURE_TEST_ROOT = _TESTS_ROOT / "architecture"


def _needs_browser_singleton_reset(request: pytest.FixtureRequest) -> bool:
    """Return whether the GlobalBrowserPool singleton must be shut down after this test.

    Browser tests always reset. Any other test that left the singleton with live
    resources (a real fetch through ``web_fetch``) must reset in its own module's
    event loop: Playwright connections die with that loop, so a later shutdown from
    another loop waits forever. A pool created at import and never used holds no
    resources and is left alone; a pool a test shut down is closed for good and would
    refuse the next test's work, so it is reset too.
    """
    if request.path.resolve().is_relative_to(_BROWSER_TEST_ROOT):
        return True
    from myrm_agent_harness.toolkits.browser.pool import peek_global_browser_pool

    pool = peek_global_browser_pool()
    return pool is not None and bool(pool._browsers or pool._launchers or pool._closed)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Align markers with CI/local memory-safe test selection.

    Every test under ``tests/architecture`` is an architecture test. The ``harness-boundary.yml`` job selects
    ``architecture and not slow``, so a file that forgot its own marker would be skipped by the very gate it
    belongs to; the directory decides instead of the author.

    ``@pytest.mark.benchmark`` tests spawn large corpora or heavy fixtures but were
    not excluded by ``-m "not performance"``. Treat them as performance tests.

    Real Chromium browser tests under ``tests/toolkits/browser`` are serialized
    when pytest-xdist is enabled to avoid N workers each launching a browser.
    """
    for item in items:
        item_path = Path(item.path).resolve()
        if item_path.is_relative_to(_ARCHITECTURE_TEST_ROOT):
            item.add_marker(pytest.mark.architecture)

        if item.get_closest_marker("benchmark") is not None and item.get_closest_marker("performance") is None:
            item.add_marker(pytest.mark.performance)

        in_browser_tree = item_path.is_relative_to(_BROWSER_TEST_ROOT)
        in_integration_tree = item_path.is_relative_to(_INTEGRATION_TEST_ROOT)
        if not in_browser_tree and not in_integration_tree:
            continue
        if item.get_closest_marker("xdist_group") is not None:
            continue
        if item.get_closest_marker("integration") is None and item.get_closest_marker("e2e") is None:
            continue
        item.add_marker(pytest.mark.xdist_group("browser_chromium"))


_BROWSER_HEAVY_TEST_MARKERS = ("integration", "e2e", "performance")
_BROWSER_REAL_CHROMIUM_CALLS = (".warmup(", ".acquire_page(")


def pytest_collection_finish(session: pytest.Session) -> None:
    """Fail fast when a browser test touches Chromium without heavy-test markers.

    Real ``warmup()`` / ``acquire_page()`` calls must not enter the default
    memory-safe suite (``-m "not integration and not e2e and not performance"``).
    """
    for item in session.items:
        item_path = Path(item.path).resolve()
        if not item_path.is_relative_to(_BROWSER_TEST_ROOT):
            continue
        if not isinstance(item, pytest.Function):
            continue
        if any(item.get_closest_marker(name) is not None for name in _BROWSER_HEAVY_TEST_MARKERS):
            continue
        try:
            source = inspect.getsource(item.function)
        except (OSError, TypeError):
            continue
        if not any(call in source for call in _BROWSER_REAL_CHROMIUM_CALLS):
            continue
        pytest.fail(
            f"{item.nodeid} calls warmup() or acquire_page() but lacks "
            "@pytest.mark.integration, e2e, or performance. "
            "Real browser tests must run outside the default suite.",
            pytrace=False,
        )


@pytest.fixture(autouse=True)
def _reset_approval_denial_state() -> Iterator[None]:
    """Isolate approval denial counters between all tests."""
    with suppress(Exception):
        from myrm_agent_harness.agent.middlewares.approval.helpers import clear_all_session_denials_for_tests

        clear_all_session_denials_for_tests()
    yield
    with suppress(Exception):
        from myrm_agent_harness.agent.middlewares.approval.helpers import clear_all_session_denials_for_tests

        clear_all_session_denials_for_tests()


@pytest.fixture(autouse=True)
def _reset_security_reviewer() -> Iterator[None]:
    """Isolate the process-global security reviewer between all tests.

    ``register_security_reviewer`` stores the reviewer in a module global, and tests
    register one inside the test body. A leftover reviewer makes ``evaluate_tool_batch``
    auto-approve instead of pausing for approval, so unrelated approval tests that
    expect a card see none.
    """
    with suppress(Exception):
        from myrm_agent_harness.agent.middlewares.approval._batch_review import register_security_reviewer

        register_security_reviewer(None)
    yield
    with suppress(Exception):
        from myrm_agent_harness.agent.middlewares.approval._batch_review import register_security_reviewer

        register_security_reviewer(None)


@pytest.fixture(autouse=True)
def _reset_idle_task_registry() -> Iterator[None]:
    """Isolate the process-wide idle-task registry binding between all tests.

    The registry binds to the first storage root it sees and warns instead of re-binding, which is
    deliberate in production. A suite reusing one process across temporary roots would otherwise
    keep the first test's database for everyone after it.
    """
    with suppress(Exception):
        from myrm_agent_harness.agent.background_worker.registry import (
            reset_idle_task_registry_for_tests,
        )

        reset_idle_task_registry_for_tests()
    yield
    with suppress(Exception):
        from myrm_agent_harness.agent.background_worker.registry import (
            reset_idle_task_registry_for_tests,
        )

        reset_idle_task_registry_for_tests()


@pytest.fixture(autouse=True)
def _reset_session_loop_guards() -> Iterator[None]:
    """Isolate the module-global session loop-guard cache between all tests.

    Each test gets its own event loop, so the guard bound through the ContextVar does
    not survive; the lookup then falls back to a dict keyed by session id. A test that
    spends the iteration budget under a session id leaves a stuck guard there, and the
    next test reusing that id gets a stuck-tool interrupt instead of its own run.
    """
    with suppress(Exception):
        from myrm_agent_harness.agent.middlewares.tooling.tool_interceptor_middleware import (
            clear_all_session_loop_guards_for_tests,
        )

        clear_all_session_loop_guards_for_tests()
    yield
    with suppress(Exception):
        from myrm_agent_harness.agent.middlewares.tooling.tool_interceptor_middleware import (
            clear_all_session_loop_guards_for_tests,
        )

        clear_all_session_loop_guards_for_tests()


@pytest.fixture(autouse=True)
def _reset_session_executor_stash() -> Iterator[None]:
    """Isolate the process-global session executor stash between all tests.

    A test that spawns a child under a fixed ``session_id`` and cancels it before
    teardown leaves a stale stashed executor; a later test reusing that id then
    recovers the stale executor instead of exercising the no-executor path.
    """
    with suppress(Exception):
        from myrm_agent_harness.toolkits.code_execution.executors.base import (
            clear_all_stashed_executors_for_tests,
        )

        clear_all_stashed_executors_for_tests()
    yield
    with suppress(Exception):
        from myrm_agent_harness.toolkits.code_execution.executors.base import (
            clear_all_stashed_executors_for_tests,
        )

        clear_all_stashed_executors_for_tests()


@pytest.fixture(autouse=True)
def _restore_chat_id_var() -> Iterator[None]:
    """Isolate the active chat id ContextVar between all tests.

    ``set_approval_session`` writes ``chat_id_var`` in the calling context; a sync
    test that never restores it leaks that id into every later test of the process,
    so code reading the active session (e.g. eviction persistence) sees a stale id
    instead of none.
    """
    from myrm_agent_harness.core.context_vars import chat_id_var

    original = chat_id_var.get()
    yield
    chat_id_var.set(original)


@pytest.fixture(autouse=True)
def _reset_mcp_tool_safety() -> Iterator[None]:
    """Start every test as an agent that routed no MCP tool.

    A sync test that binds the records of MCP tools in the main context would hand them to every later test of the
    process, where an unrelated tool with the same name would resolve to another test's safety record and be
    scheduled and guarded differently.
    """
    from myrm_agent_harness.core.security.tool_registry import NO_MCP_TOOL_SAFETY, mcp_tool_safety_var

    token = mcp_tool_safety_var.set(NO_MCP_TOOL_SAFETY)
    yield
    mcp_tool_safety_var.reset(token)


@pytest.fixture(autouse=True)
def _reset_taint_tracker() -> Iterator[None]:
    """Isolate the taint tracker and the credential taints of every session between all tests.

    ``get_taint_tracker()`` creates one tracker lazily and every later test (sync, or async on a copied
    context) shares that object, so a test that records a taint label leaves every later test of the
    worker tainted; code that propagates child taint to a parent then runs with a label nobody set.
    ``reset_taint_tracker()`` carries the credential-class labels (SECRET, PII_SENSITIVE) over from the
    run's session, and that store is process-level, so only ``clear_all_taint_sessions_for_tests()`` hands
    the next test a process with nothing recorded: a leftover SECRET makes every later tool answer in the
    process start with the security warning.
    """
    from myrm_agent_harness.agent.security.guards.taint_tracker import clear_all_taint_sessions_for_tests

    clear_all_taint_sessions_for_tests()
    yield
    clear_all_taint_sessions_for_tests()


@pytest.fixture(autouse=True)
def _reset_active_tool_publication() -> Iterator[None]:
    """Isolate the published active tool registry and resolved tools between all tests.

    Building or running an agent publishes both in process-wide session maps. Without a reset the
    registry of an earlier test shadows the one a later test hands to a middleware directly, so the
    dynamic tool lookup misses and the tool call arrives unresolved.
    """
    from myrm_agent_harness.agent.middlewares._session_context import clear_active_tools_for_tests

    clear_active_tools_for_tests()
    yield
    clear_active_tools_for_tests()


@pytest.fixture(autouse=True)
def _isolate_subagent_checkpointer() -> Iterator[None]:
    """Give every test its own subagent checkpointer singleton.

    The shared SQLite saver and the asyncio locks inside it bind to the event loop of the first test that
    contends on them. A test that ends while holding the saver lock leaves it locked, and every later
    subagent run of the worker (each on its own loop) then fails with
    ``<Lock [locked]> is bound to a different event loop``.
    """
    from myrm_agent_harness.agent.sub_agents.checkpointer import reset_subagent_checkpointer

    reset_subagent_checkpointer()
    yield
    reset_subagent_checkpointer()


@pytest.fixture(autouse=True)
async def _reset_global_browser_pool_singleton(request: pytest.FixtureRequest) -> AsyncIterator[None]:
    """Shut down GlobalBrowserPool singleton after browser-related tests.

    ``get_global_browser_pool()`` keeps a module-level instance with a lifecycle
    background task; without teardown, Chromium workers can outlive the test.
    Scoped to browser/integration/e2e paths to avoid async fixture overhead on
    the full ~20k unit-test matrix.
    """
    yield
    if not _needs_browser_singleton_reset(request):
        return

    try:
        from myrm_agent_harness.toolkits.browser.pool import shutdown_global_browser_pool

        with suppress(Exception):
            await shutdown_global_browser_pool()
    except ImportError:
        pass


@pytest.fixture
def outside_tmp_path() -> Iterator[Path]:
    """Scratch directory outside ``/tmp``.

    The command and path validators always allow ``/tmp``, and pytest's ``tmp_path`` lives there on
    Linux (not on macOS). Tests that assert a location is blocked unless it is whitelisted need a
    directory the validators do not already allow, on every platform.
    """
    with tempfile.TemporaryDirectory(prefix="myrm_test_", dir="/var/tmp") as root:
        yield Path(root).resolve()


# ---------------------------------------------------------------------------
# Blocking-IO runtime detection (blockbuster)
#
# Follows deer-flow's pattern: blockbuster is opt-in via the
# ``tests/blocking_io/`` directory. Tests in that directory run under
# a strict blockbuster gate; all other tests are unaffected.
#
# Individual tests elsewhere can also opt-in by using the
# ``blocking_io_gate`` fixture directly.
# ---------------------------------------------------------------------------

_SCANNED_MODULES: tuple[str, ...] = ("myrm_agent_harness",)

_BLOCKING_IO_TEST_ROOT = Path(__file__).resolve().parent / "blocking_io"


@contextmanager
def _blocking_io_gate_ctx() -> Iterator[BlockBuster]:
    """Activate blockbuster scoped to harness business code only."""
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


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item: pytest.Item) -> Iterator[None]:
    """Auto-gate tests under tests/blocking_io/ with blockbuster.

    Uses ``pytest_runtest_call`` (not ``pytest_runtest_protocol``) so
    session-scoped fixtures run outside the blockbuster gate.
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
