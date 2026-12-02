"""The host marker an agent's environment carries, as a test expects to find it.

``build_safe_env`` writes ``MYRM_AGENT_HOST`` only where the marker can be read, and Windows has none, so an expected
environment that names the entry unconditionally fails there for a reason that has nothing to do with what the test checks.
"""

from __future__ import annotations

from myrm_agent_harness.toolkits.acp.runtime.orphans import HOST_ENV, host_marker


def host_marker_env() -> dict[str, str]:
    """``{HOST_ENV: marker}`` on a host that has a marker, ``{}`` on one that has none."""
    marker = host_marker()
    return {} if marker is None else {HOST_ENV: marker}
