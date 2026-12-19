"""Reading the runtime events the ACP tests collect.

The payload of an event is typed loosely, so each read of an error payload is checked here, once, instead of at every
assertion.
"""

from __future__ import annotations

from myrm_agent_harness.toolkits.acp.types import AcpError, RuntimeEvent


def error_of(event: RuntimeEvent) -> AcpError:
    """The ``AcpError`` an ERROR event carries."""
    error = event.data["error"]
    assert isinstance(error, AcpError)
    return error
