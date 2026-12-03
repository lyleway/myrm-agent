"""@input: tests.support.chrome_mcp_e2e (ChromeMcpClient, McpPage), tests.support.e2e_runtime_guard (heartbeat_once)
@output: PanelNode, PanelReading, read_panel, poll_panel, wait_for_panel
@pos: [T] what the chat page's subagent panel shows, read from the page: the nodes of the store behind the dashboard and whether the dashboard's trigger button still spins.
"""

from __future__ import annotations

import json
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage
from tests.support.e2e_runtime_guard import heartbeat_once

_POLL_SECONDS = 0.5

# The store is a development-build handle; the trigger is the dashboard's button, which spins while a node runs.
_READ_PANEL_JS = """(() => {
  const store = window.__myrmSubagentStore;
  if (!store) return { ready: false };
  const trigger = document.querySelector('[data-testid="subagent-dashboard-trigger"]');
  return {
    ready: true,
    nodes: Object.values(store.getState().nodes).map((node) => ({
      id: node.task_id,
      status: node.status,
      started: Boolean(node.startedAt),
    })),
    triggerShown: Boolean(trigger),
    triggerSpins: Boolean(trigger && trigger.querySelector('.animate-spin')),
  };
})()"""


@dataclass(frozen=True)
class PanelNode:
    """One subagent of the panel: its status, and whether the stream announced its start (a node built from a snapshot alone was not)."""

    task_id: str
    status: str
    announced: bool


@dataclass(frozen=True)
class PanelReading:
    """The panel at one moment; ``ready`` is false while the page does not hold the store yet."""

    ready: bool
    nodes: tuple[PanelNode, ...]
    trigger_shown: bool
    trigger_spins: bool

    @property
    def running(self) -> int:
        """The count the dashboard's trigger shows as active."""
        return sum(1 for node in self.nodes if node.status == "running")

    @property
    def announced(self) -> int:
        return sum(1 for node in self.nodes if node.announced)

    @property
    def statuses(self) -> dict[str, int]:
        return dict(Counter(node.status for node in self.nodes))

    @property
    def at_rest(self) -> bool:
        """The store is on the page, no node runs and the trigger does not spin."""
        return self.ready and self.running == 0 and not self.trigger_spins

    @property
    def brief(self) -> str:
        return f"ready={self.ready} nodes={len(self.nodes)} announced={self.announced} {self.statuses} spins={self.trigger_spins}"


def _node(raw: object) -> PanelNode:
    assert isinstance(raw, dict), raw
    return PanelNode(task_id=str(raw.get("id")), status=str(raw.get("status")), announced=raw.get("started") is True)


def read_panel(client: ChromeMcpClient, page: McpPage) -> PanelReading:
    """Read the subagent store and the dashboard's trigger in one page evaluation."""
    raw = client.evaluate(page, _READ_PANEL_JS, timeout_sec=15.0)
    assert isinstance(raw, dict), raw
    if raw.get("ready") is not True:
        return PanelReading(ready=False, nodes=(), trigger_shown=False, trigger_spins=False)
    nodes = raw.get("nodes")
    assert isinstance(nodes, list), json.dumps(raw)[:500]
    return PanelReading(
        ready=True,
        nodes=tuple(_node(node) for node in nodes),
        trigger_shown=raw.get("triggerShown") is True,
        trigger_spins=raw.get("triggerSpins") is True,
    )


def poll_panel(
    client: ChromeMcpClient, page: McpPage, condition: Callable[[PanelReading], bool], *, timeout_sec: float
) -> tuple[PanelReading, float | None]:
    """Read the panel until ``condition`` holds: the last reading, and the seconds it took (None when ``timeout_sec`` passed first)."""
    started = time.monotonic()
    deadline = started + timeout_sec
    reading = read_panel(client, page)
    while not condition(reading):
        if time.monotonic() >= deadline:
            return reading, None
        heartbeat_once()
        time.sleep(_POLL_SECONDS)
        reading = read_panel(client, page)
    return reading, time.monotonic() - started


def wait_for_panel(
    client: ChromeMcpClient, page: McpPage, condition: Callable[[PanelReading], bool], *, what: str, timeout_sec: float
) -> PanelReading:
    """Like ``poll_panel``, failing with the last reading when ``condition`` does not hold within ``timeout_sec``."""
    reading, took = poll_panel(client, page, condition, timeout_sec=timeout_sec)
    assert took is not None, f"{what}: not reached within {timeout_sec:.0f}s; last reading {reading.brief}"
    return reading
