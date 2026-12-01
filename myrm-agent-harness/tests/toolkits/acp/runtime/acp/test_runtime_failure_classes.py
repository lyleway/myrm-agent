"""How an ACP runtime names what went wrong with a turn: an agent that wants a login, an agent that is gone."""

from __future__ import annotations

import acp
import pytest

from myrm_agent_harness.toolkits.acp.runtime.acp.runtime import AcpRuntime
from myrm_agent_harness.toolkits.acp.types import AcpErrorCode, RuntimeConfig
from tests.toolkits.acp.host_paths import absolute


def _runtime() -> AcpRuntime:
    return AcpRuntime("agent", RuntimeConfig(backend_type="acp", command="agent"), workspace=absolute("tmp", "ws"))


@pytest.mark.parametrize(
    "gone",
    [ConnectionError("Connection closed"), BrokenPipeError("pipe"), ConnectionResetError("reset")],
    ids=["closed", "broken-pipe", "reset"],
)
def test_an_agent_whose_stdio_closed_under_the_turn_is_a_retryable_crash(gone: ConnectionError) -> None:
    error = _runtime()._classify_failure(gone)

    assert error is not None
    assert error.code is AcpErrorCode.PROCESS_CRASHED
    assert error.retryable
    assert "Agent 'agent' stopped while it was working" in error.message
    assert str(gone) in error.message


def test_an_agent_that_wants_a_login_is_an_auth_failure() -> None:
    error = _runtime()._classify_failure(acp.RequestError.auth_required())

    assert error is not None
    assert error.code is AcpErrorCode.AUTH_FAILED
    assert not error.retryable


@pytest.mark.parametrize("other", [RuntimeError("boom"), acp.RequestError.invalid_params({"why": "scripted"})])
def test_any_other_failure_stays_unnamed(other: Exception) -> None:
    assert _runtime()._classify_failure(other) is None
