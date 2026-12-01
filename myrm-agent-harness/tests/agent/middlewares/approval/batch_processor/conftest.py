"""Isolation of the process-wide approval state for the batch-processor tests."""

import pytest

from myrm_agent_harness.agent.middlewares.approval.batch_processor import (
    register_security_reviewer,
    reset_runtime_domains,
)


@pytest.fixture(autouse=True)
def _isolation():
    """Reset global state before and after each test.

    The cleanup has to run as teardown too: several tests register a security reviewer
    inside the test body, and a leftover reviewer makes unrelated approval tests
    auto-approve their tool calls in the same worker.
    """
    _reset_approval_globals()
    yield
    _reset_approval_globals()


def _reset_approval_globals() -> None:
    import myrm_agent_harness.agent.security.approval_flow as approval_flow
    from myrm_agent_harness.agent.middlewares.approval import get_approval_rate_limiter
    from myrm_agent_harness.agent.middlewares.approval.helpers import (
        reset_denial_counter,
    )
    from myrm_agent_harness.agent.security.guards.taint_tracker import (
        reset_taint_tracker,
    )

    approval_flow._allowlist = approval_flow.Allowlist()
    reset_taint_tracker()
    reset_denial_counter()
    get_approval_rate_limiter().reset(None)
    register_security_reviewer(None)
    reset_runtime_domains()
