"""@input: tests.support.chrome_mcp_e2e (ChromeMcpClient, McpPage), tests.support.e2e_runtime_guard (heartbeat_once)
@output: PanelNode, PanelReading, PanelUpdates, read_panel, read_updates, poll_panel, wait_for_announced_workers
@pos: [T] what the chat page's subagent panel shows, read from the page: the nodes of the store behind the dashboard, whether the dashboard's trigger button still spins, and the ``subagents_updated`` events the page's global event channel handed it.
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

# The dashboard learns of a subagent's end from the window event the global event channel relays; the recorder keeps each one with the
# statuses of the tree it carries (null: no tree, a signal to refetch) and the page's clock at its arrival (the clock of the readings of a
# stopped run), so a panel that stays behind shows whether the page was told, and when.
_RECORD_UPDATES_JS = """(() => {
  if (!window.__panelUpdates) {
    window.__panelUpdates = [];
    window.addEventListener('subagents_updated', (event) => {
      const tree = event.detail && Array.isArray(event.detail.tree) ? event.detail.tree : null;
      window.__panelUpdates.push({ pageMs: Math.round(performance.now()), tree: tree ? tree.map((node) => String(node.status)) : null });
    });
  }
  return window.__panelUpdates;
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


@dataclass(frozen=True)
class PanelUpdates:
    """The ``subagents_updated`` events the page received since its recorder was installed: the statuses of each tree, and the page's
    clock (ms since it opened) when each arrived."""

    trees: tuple[tuple[str, ...] | None, ...]
    page_ms: tuple[int, ...]

    @property
    def count(self) -> int:
        return len(self.trees)

    @property
    def brief(self) -> str:
        last = next((tree for tree in reversed(self.trees) if tree is not None), None)
        return (
            f"{self.count} events at page ms {list(self.page_ms)}, last tree {dict(Counter(last)) if last is not None else None}"
        )


def _node(raw: object) -> PanelNode:
    assert isinstance(raw, dict), raw
    return PanelNode(task_id=str(raw.get("id")), status=str(raw.get("status")), announced=raw.get("started") is True)


def read_updates(client: ChromeMcpClient, page: McpPage) -> PanelUpdates:
    """Install the page's recorder of ``subagents_updated`` events when it is not there yet, and read what it holds."""
    raw = client.evaluate(page, _RECORD_UPDATES_JS, timeout_sec=15.0)
    assert isinstance(raw, list), raw
    trees: list[tuple[str, ...] | None] = []
    page_ms: list[int] = []
    for entry in raw:
        assert isinstance(entry, dict), raw
        statuses = entry.get("tree")
        arrived = entry.get("pageMs")
        assert statuses is None or isinstance(statuses, list), raw
        assert isinstance(arrived, int), raw
        trees.append(None if statuses is None else tuple(str(status) for status in statuses))
        page_ms.append(arrived)
    return PanelUpdates(trees=tuple(trees), page_ms=tuple(page_ms))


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


def wait_for_announced_workers(
    client: ChromeMcpClient,
    page: McpPage,
    *,
    workers: int,
    made_calls: Callable[[], int],
    expected_calls: int,
    timeout_sec: float,
    stall_sec: float,
) -> tuple[PanelReading, bool]:
    """Wait until the stream has announced ``workers`` subagents to the page: the reading and True.

    A model that asks for many workers makes its delegations together, in one message. When the page's count of them stays short of
    ``expected_calls`` for ``stall_sec`` after it last grew, or ``timeout_sec`` passes with the count still short, the model never asked
    for that many workers: the last reading and False, and the turn does not count. A turn in which the model made them all, yet the
    page was not told of the workers within ``timeout_sec``, is the manager's or the page's failure and fails here with the last reading.
    """
    seen_calls = 0
    grew_at = time.monotonic()

    def stalled() -> bool:
        nonlocal seen_calls, grew_at
        calls = made_calls()
        if calls != seen_calls:
            seen_calls, grew_at = calls, time.monotonic()
        return 0 < seen_calls < expected_calls and time.monotonic() - grew_at >= stall_sec

    reading, _ = poll_panel(client, page, lambda p: p.announced >= workers or stalled(), timeout_sec=timeout_sec)
    if reading.announced >= workers:
        return reading, True
    calls = made_calls()
    assert calls < expected_calls, (
        f"all {calls} delegations were made, yet {workers} workers were not announced to the page within {timeout_sec:.0f}s; "
        f"last reading {reading.brief}"
    )
    return reading, False
