"""The ACP failures a turn names for its host: a refused login, and an agent that stopped while it was working.

[INPUT]
- toolkits.acp.runtime.acp.sessions::AUTH_REQUIRED_CODE (POS: The continuity half of AcpRuntime)
- toolkits.acp.types::AcpError, AcpErrorCode (POS: ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, serving as the foundation for the entire ACP module.)

[OUTPUT]
- classify_failure: the ACP error that an exception of an agent's turn stands for, or None for a failure that is not named

[POS]
ACP failure classification of AcpRuntime: the two failures an ACP agent can be known to cause, each with its retryability.
"""

from __future__ import annotations

from myrm_agent_harness.toolkits.acp.runtime.acp.sessions import AUTH_REQUIRED_CODE
from myrm_agent_harness.toolkits.acp.types import AcpError, AcpErrorCode


def classify_failure(name: str, exc: Exception) -> AcpError | None:
    if isinstance(exc, ConnectionError):
        # The SDK fails the request in flight this way when the agent's stdio closes under it: the process is gone,
        # and the next turn starts it again (``is_alive`` is false), as it does for a CLI or app server that crashed.
        message = f"Agent '{name}' stopped while it was working: {exc}"
        return AcpError(AcpErrorCode.PROCESS_CRASHED, message, retryable=True)
    try:
        from acp import RequestError
    except ImportError:
        return None
    if isinstance(exc, RequestError) and exc.code == AUTH_REQUIRED_CODE:
        return AcpError(AcpErrorCode.AUTH_FAILED, str(exc))
    return None
