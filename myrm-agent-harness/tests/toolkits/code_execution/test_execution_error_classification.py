"""What classifies a failed execution: the exception it ends with, and whether the sandbox let the network through.

The tracebacks are what the local executor returned for a refused and for a blocked connection (the python tool, with
``socket`` and with ``urllib``), abridged and with host paths scrubbed the way ``ExecutionResult`` scrubs them.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.toolkits.code_execution.config import ExecutionConfig
from myrm_agent_harness.toolkits.code_execution.executors.local.executor import LocalExecutor
from myrm_agent_harness.toolkits.code_execution.executors.models import ExecutionContext, ExecutionResult
from tests.support.fake_process import FakeProcess

_USER_FRAME = """\
  File "<ABS_PATH>", line 547, in main
    exec(code_object, exec_globals, exec_globals)
    ~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
"""

# ``urllib`` frames: the source lines name ``timeout``, which says nothing about how the call failed.
_URLLIB_FRAMES = """\
  File "<HOME>/python3.13/urllib/request.py", line 1319, in do_open
    h.request(req.get_method(), req.selector, req.data, headers,
              encode_chunked=req.has_header('Transfer-encoding'))
  File "<HOME>/python3.13/http/client.py", line 1023, in connect
    self.sock = self._create_connection(
        (self.host,self.port), self.timeout, self.source_address)
  File "<HOME>/python3.13/socket.py", line 849, in create_connection
    sock.connect(sa)
"""

_REFUSED_SOCKET = f"""\
Traceback (most recent call last):
{_USER_FRAME}  File "<string>", line 2, in <module>
  File "<HOME>/python3.13/socket.py", line 849, in create_connection
    sock.connect(sa)
    ~~~~~~~~~~~~^^^^
ConnectionRefusedError: [Errno 61] Connection refused
"""

_REFUSED_URLLIB = f"""\
Traceback (most recent call last):
{_URLLIB_FRAMES}ConnectionRefusedError: [Errno 61] Connection refused

During handling of the above exception, another exception occurred:

Traceback (most recent call last):
{_USER_FRAME}  File "<string>", line 2, in <module>
  File "<HOME>/python3.13/urllib/request.py", line 189, in urlopen
    return opener.open(url, data, timeout)
  File "<HOME>/python3.13/urllib/request.py", line 1322, in do_open
    raise URLError(err)
urllib.error.URLError: <urlopen error [Errno 61] Connection refused>
"""

_BLOCKED_FRAME = """\
  File "<ABS_PATH>", line 278, in audit_hook
    raise SecurityError("Network access is blocked by sandbox policy.")
SecurityError: Network access is blocked by sandbox policy.
"""

_BLOCKED_SOCKET = f"""\
Traceback (most recent call last):
{_USER_FRAME}  File "<string>", line 2, in <module>
  File "<HOME>/python3.13/socket.py", line 849, in create_connection
    sock.connect(sa)
{_BLOCKED_FRAME}"""

_BLOCKED_URLLIB = f"""\
Traceback (most recent call last):
{_USER_FRAME}  File "<string>", line 2, in <module>
  File "<HOME>/python3.13/urllib/request.py", line 189, in urlopen
    return opener.open(url, data, timeout)
{_URLLIB_FRAMES}{_BLOCKED_FRAME}"""

_UNREACHABLE = "OSError: [Errno 101] Network is unreachable\n"

_REFUSED = pytest.mark.parametrize("stderr", [_REFUSED_SOCKET, _REFUSED_URLLIB], ids=["socket", "urllib"])
_BLOCKED = pytest.mark.parametrize("stderr", [_BLOCKED_SOCKET, _BLOCKED_URLLIB], ids=["socket", "urllib"])


def _traceback(source: str, exception: str) -> str:
    return f'Traceback (most recent call last):\n  File "<string>", line 1, in <module>\n    {source}\n{exception}\n'


def _failed(stderr: str, network_open: bool | None) -> ExecutionResult:
    return ExecutionResult(
        success=False,
        error=stderr.strip().splitlines()[-1],
        stderr=stderr,
        network_open=network_open,
    )


@_REFUSED
def test_refused_connection_is_an_ordinary_failure_when_the_network_is_open(stderr: str) -> None:
    result = _failed(stderr, network_open=True)

    assert result.error_category == "unknown"
    assert result.error_hint is None


@_BLOCKED
@pytest.mark.parametrize("network_open", [False, None], ids=["closed", "unknown"])
def test_sandbox_block_message_is_network_blocked(stderr: str, network_open: bool | None) -> None:
    result = _failed(stderr, network_open=network_open)

    assert result.error_category == "network_blocked"
    assert result.error_hint is not None
    assert "blocked" in result.error_hint


@pytest.mark.parametrize(
    ("network_open", "category"),
    [(True, "unknown"), (False, "network_blocked"), (None, "network_blocked")],
    ids=["open", "closed", "unknown"],
)
def test_no_route_is_a_block_only_when_the_network_is_not_open(network_open: bool | None, category: str) -> None:
    assert _failed(_UNREACHABLE, network_open).error_category == category


@pytest.mark.parametrize("network_open", [True, False, None], ids=["open", "closed", "unknown"])
def test_source_line_does_not_decide_the_category(network_open: bool | None) -> None:
    stderr = _traceback(
        "rows = fetch(url, timeout=3)  # ConnectionRefusedError, Permission denied, ModuleNotFoundError",
        "KeyError: 'rows'",
    )

    assert _failed(stderr, network_open).error_category == "unknown"


@pytest.mark.parametrize(
    ("stderr", "category"),
    [
        (_traceback("wait()", "TimeoutError: timed out"), "timeout"),
        (_traceback("import x", "ModuleNotFoundError: No module named 'x'"), "import"),
        ("tee: out.txt: Permission denied\n", "permission_denied"),
    ],
    ids=["timeout", "import", "permission"],
)
def test_exception_line_still_decides_the_category(stderr: str, category: str) -> None:
    assert _failed(stderr, network_open=True).error_category == category


@pytest.mark.parametrize(
    ("allow_network", "stderr", "category"),
    [
        (True, _REFUSED_SOCKET, "unknown"),
        (True, _REFUSED_URLLIB, "unknown"),
        (False, _BLOCKED_SOCKET, "network_blocked"),
        (False, _BLOCKED_URLLIB, "network_blocked"),
    ],
    ids=["open-socket", "open-urllib", "closed-socket", "closed-urllib"],
)
@pytest.mark.asyncio
async def test_python_run_is_classified_by_its_own_network_policy(
    allow_network: bool, stderr: str, category: str
) -> None:
    executor = LocalExecutor(ExecutionConfig())
    context = ExecutionContext(session_id="test_session", code="print(1)", allow_network=allow_network)

    with patch(
        "myrm_agent_harness.toolkits.code_execution.executors.local.executor.asyncio.create_subprocess_exec"
    ) as mock_exec:
        mock_exec.return_value = FakeProcess(stdout=b"", stderr=stderr.encode(), returncode=1)

        result = await executor.execute(context)

    assert result.network_open is allow_network
    assert result.error_category == category


@pytest.mark.parametrize(
    ("allow_network", "sandboxed", "network_open", "category"),
    [
        (True, True, True, "unknown"),
        (True, False, True, "unknown"),
        (False, False, True, "unknown"),
        (False, True, False, "network_blocked"),
    ],
    ids=["allowed", "allowed-unsandboxed", "forbidden-unsandboxed", "forbidden-sandboxed"],
)
@pytest.mark.asyncio
async def test_bash_run_is_classified_by_the_policy_its_shell_runs_under(
    allow_network: bool, sandboxed: bool, network_open: bool, category: str
) -> None:
    """The shell outlives the command, so its own policy counts, and a policy nothing enforces keeps nothing out."""
    executor = LocalExecutor(ExecutionConfig())
    context = ExecutionContext(
        session_id="test_session", code="echo probe", timeout=10, allow_network=not allow_network
    )
    session = SimpleNamespace(
        config=SimpleNamespace(allow_network=allow_network),
        is_sandboxed=sandboxed,
        execute=AsyncMock(
            return_value=SimpleNamespace(
                success=False, exit_code=1, stdout="", stderr="connect: Network is unreachable", error=None
            )
        ),
    )

    with patch.object(executor, "_get_or_create_bash_session", new_callable=AsyncMock, return_value=session):
        result = await executor.execute_bash(context)

    assert result.network_open is network_open
    assert result.error_category == category
