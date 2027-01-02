"""Shared fixtures for the approval edge-case test modules."""

import pytest


class MockRuntime:
    pass


@pytest.fixture(autouse=True)
def _isolation() -> None:
    """Reset global state for test isolation."""
    import myrm_agent_harness.agent.security.approval_flow as approval_flow
    from myrm_agent_harness.agent.middlewares.approval import get_approval_rate_limiter
    from myrm_agent_harness.agent.middlewares.approval.helpers import (
        clear_all_session_denials_for_tests,
    )
    from myrm_agent_harness.agent.security.guards.taint_tracker import (
        reset_taint_tracker,
    )

    approval_flow._allowlist = approval_flow.Allowlist()
    reset_taint_tracker()
    clear_all_session_denials_for_tests()
    get_approval_rate_limiter().reset(None)
