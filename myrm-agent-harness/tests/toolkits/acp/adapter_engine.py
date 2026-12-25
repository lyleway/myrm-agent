"""A test contract for an agent that is reached through an adapter and gives no proof that it asks.

No registered agent has that shape yet, so what decides how such an agent is found, started, refused and judged is shown
on this one. ``add_to_registry`` puts it among the registered agents for the length of a test.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.acp.drivers import AcpAdapter, DriverSpec, PermissionFlags, all_drivers, registry

ADAPTER_ENGINE = DriverSpec(
    backend="relay",
    title="Relay",
    default_name="relay-agent",
    description="A test agent that speaks ACP only through its adapter",
    npm_package="relay-agent-cli",
    home_env="RELAY_HOME",
    home_dir=".relay",
    credential_files=("auth.json",),
    login_args=(),
    logout_args=None,
    api_key_env=("RELAY_API_KEY",),
    transport="acp",
    acp_no_ask_proof=True,
    adapter=AcpAdapter(package="relay-acp-bridge", version="1.2.3", executable="relay-acp"),
    minimum_version=(1, 0, 0),
    permission_flags=PermissionFlags(names=frozenset({"--yolo"}), value_names=frozenset()),
    match_whole_word=True,
)


def add_to_registry(monkeypatch: pytest.MonkeyPatch) -> DriverSpec:
    """Put ``ADAPTER_ENGINE`` among the registered agents until the test ends."""
    monkeypatch.setattr(registry, "_REGISTRY", registry._index([*all_drivers(), ADAPTER_ENGINE]))
    return ADAPTER_ENGINE
