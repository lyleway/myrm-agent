"""What the chat page shows of its runs once the user stopped one: the reading side of the Stop-settles-the-run Chrome E2E.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: CDP page helpers)
- tests.support.e2e_runtime_guard (POS: heartbeat of a waiting test)

[OUTPUT]
- RunReading / PageReading: what one assistant message, and the page as a whole, showed at one moment
- read_page(): the chat store's assistant messages next to what their rows on the page do (stop notice, endless animations)
- describe_motion(): where the page's motion is, for the failure message of a run that shows none
- wait_for_page(): poll the reading until a condition holds, failing with the last reading
- wait_until(): poll any condition (a process of the turn is up) with the test's heartbeat

[POS]
Used by tests/e2e/test_stop_settles_run_chrome_e2e.py. A run is settled when its row shows the stop notice and nothing in it moves
for good; "moves for good" means a CSS animation that never ends (spinner, pulse), which is what a run in flight shows.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage
from tests.support.e2e_runtime_guard import heartbeat_once

# The step the page appends to a run the user stopped, and the banner text under such an answer (English and Chinese locales).
_CANCELLED_STEP_KEY = "agent_cancelled"
_STOP_NOTICE_PATTERN = "Generation stopped|已停止生成"
_MOTION_REPORT_CHARS = 6000

# The answer of a message as the user sees it is the ``assistant-message`` root that holds the message id: the list wraps each message
# in an element carrying the id and the answer body carries it too, so the id is looked up above the root and inside it. A message the
# list does not render (out of view) has no root and reads as absent.
_ROW_OF_JS = """const idOf = (root) => (root.closest('[data-message-id]') ?? root.querySelector('[data-message-id]'))?.getAttribute('data-message-id') ?? null;
  const rowOf = (messageId) => [...document.querySelectorAll('[data-test-id="assistant-message"]')].find((root) => idOf(root) === messageId) ?? null;"""

_READ_PAGE_JS = f"""(() => {{
  const state = window.__myrmChatStore?.getState?.();
  if (!state) return {{ ready: false, err: 'no-store' }};
  {_ROW_OF_JS}
  const endless = (animation) => animation.playState === 'running' && animation.effect?.getComputedTiming?.().iterations === Infinity;
  const label = (animation) => `${{animation.animationName ?? animation.transitionProperty ?? 'animation'}}<${{animation.effect?.target?.tagName?.toLowerCase() ?? '?'}}>`;
  const runs = (state.messages ?? []).filter((message) => message.role === 'assistant').map((message) => {{
    const row = rowOf(String(message.messageId));
    const steps = message.progressSteps ?? [];
    return {{
      messageId: String(message.messageId),
      completionStatus: message.completionStatus ?? null,
      stepKeys: steps.map((step) => step.step_key),
      runningSteps: steps.filter((step) => step.status === 'running').length,
      rowPresent: Boolean(row),
      endlessAnimations: row ? row.getAnimations({{ subtree: true }}).filter(endless).map(label) : [],
      stopNoticeShown: row ? /{_STOP_NOTICE_PATTERN}/.test(row.innerText || '') : false,
    }};
  }});
  return {{
    ready: true,
    loading: Boolean(state.loading),
    reducedMotion: window.matchMedia('(prefers-reduced-motion: reduce)').matches,
    runs,
  }};
}})()"""

# Where the page's motion is when a run shows none: the start of the run's answer, every animation of the document with the answer it
# sits in, every element that carries an animation class, and whether the page is visible.
_DESCRIBE_MOTION_JS = """((messageId) => {
  __ROW_OF__
  const answerOf = (node) => {
    const root = node?.closest?.('[data-test-id="assistant-message"]');
    return root ? idOf(root) : null;
  };
  const row = rowOf(messageId);
  const animations = document.getAnimations().map((animation) => {
    const target = animation.effect?.target;
    const iterations = animation.effect?.getComputedTiming?.().iterations;
    return {
      name: animation.animationName ?? animation.transitionProperty ?? 'animation',
      state: animation.playState,
      iterations: iterations === Infinity ? 'infinite' : (iterations ?? null),
      target: `${target?.tagName?.toLowerCase() ?? '?'}.${String(target?.className ?? '').slice(0, 40)}`,
      answer: answerOf(target),
    };
  });
  const classed = [...document.querySelectorAll('[class*="animate-"]')].map((node) => ({
    tag: node.tagName.toLowerCase(),
    classes: String(node.className).split(/\\s+/).filter((name) => name.startsWith('animate-')).join(' '),
    answer: answerOf(node),
  }));
  return {
    visibility: document.visibilityState,
    focused: document.hasFocus(),
    rowText: row ? (row.innerText || '').slice(0, 300) : null,
    rowHtml: row ? row.outerHTML.slice(0, 1500) : null,
    animations,
    animateClassed: classed,
  };
})""".replace("__ROW_OF__", _ROW_OF_JS)


@dataclass(frozen=True)
class RunReading:
    """One assistant message: what the store holds of its run and what its row on the page does."""

    message_id: str
    completion_status: str | None
    step_keys: tuple[str, ...]
    running_steps: int
    row_present: bool
    endless_animations: tuple[str, ...]
    stop_notice_shown: bool

    @property
    def cancelled_steps(self) -> int:
        return self.step_keys.count(_CANCELLED_STEP_KEY)

    @property
    def marked_cancelled(self) -> bool:
        """The run is on the page and reads as stopped: the cancelled status, one cancelled step and the notice, with no step still running."""
        return (
            self.row_present
            and self.completion_status == "cancelled"
            and self.cancelled_steps == 1
            and self.stop_notice_shown
            and self.running_steps == 0
        )

    @property
    def settled(self) -> bool:
        """The run is marked cancelled and nothing in its row moves for good."""
        return self.marked_cancelled and not self.endless_animations


@dataclass(frozen=True)
class PageReading:
    """The chat page at one moment: the store's global loading flag and one reading per assistant message, oldest first."""

    loading: bool
    reduced_motion: bool
    runs: tuple[RunReading, ...]


def _strings(value: object) -> tuple[str, ...]:
    return tuple(str(item) for item in value) if isinstance(value, list) else ()


def _run(raw: object) -> RunReading:
    assert isinstance(raw, dict), raw
    status = raw.get("completionStatus")
    running_steps = raw.get("runningSteps")
    return RunReading(
        message_id=str(raw.get("messageId")),
        completion_status=str(status) if status is not None else None,
        step_keys=_strings(raw.get("stepKeys")),
        running_steps=running_steps if isinstance(running_steps, int) else -1,
        row_present=raw.get("rowPresent") is True,
        endless_animations=_strings(raw.get("endlessAnimations")),
        stop_notice_shown=raw.get("stopNoticeShown") is True,
    )


def read_page(client: ChromeMcpClient, page: McpPage) -> PageReading:
    """Read the chat store and the rows of its assistant messages in one page evaluation."""
    raw = client.evaluate(page, _READ_PAGE_JS, timeout_sec=15.0)
    assert isinstance(raw, dict) and raw.get("ready") is True, raw
    runs = raw.get("runs")
    assert isinstance(runs, list), raw
    return PageReading(
        loading=raw.get("loading") is True,
        reduced_motion=raw.get("reducedMotion") is True,
        runs=tuple(_run(run) for run in runs),
    )


def describe_motion(client: ChromeMcpClient, page: McpPage, message_id: str) -> str:
    """Where the motion of the page is (see ``_DESCRIBE_MOTION_JS``), as one line for a failure message."""
    raw = client.evaluate(page, f"{_DESCRIBE_MOTION_JS}({json.dumps(message_id)})", timeout_sec=15.0)
    return json.dumps(raw, ensure_ascii=False)[:_MOTION_REPORT_CHARS]


def wait_until(condition: Callable[[], bool], *, what: str, timeout_sec: float) -> None:
    """Poll ``condition`` until it holds; fail once ``timeout_sec`` has passed."""
    deadline = time.monotonic() + timeout_sec
    while not condition() and time.monotonic() < deadline:
        heartbeat_once()
        time.sleep(0.5)
    assert condition(), f"{what}: not reached within {timeout_sec:.0f}s"


def wait_for_page(
    client: ChromeMcpClient,
    page: McpPage,
    condition: Callable[[PageReading], bool],
    *,
    what: str,
    timeout_sec: float,
) -> PageReading:
    """Poll the page until ``condition`` holds; fail with the last reading when it does not within ``timeout_sec``."""
    deadline = time.monotonic() + timeout_sec
    reading = read_page(client, page)
    while not condition(reading) and time.monotonic() < deadline:
        heartbeat_once()
        time.sleep(0.5)
        reading = read_page(client, page)
    assert condition(reading), f"{what}: not reached within {timeout_sec:.0f}s; last reading {reading}"
    return reading
