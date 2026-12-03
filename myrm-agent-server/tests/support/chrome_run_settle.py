"""What the chat page shows of its runs once the user stopped one: the reading side of the Stop-settles-the-run Chrome E2E.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: CDP page helpers)
- tests.support.e2e_runtime_guard (POS: heartbeat of a waiting test)

[OUTPUT]
- RunReading / PageReading: what one assistant message, and the page as a whole, showed at one moment
- read_page(): the chat store's assistant messages next to what their rows on the page do (stop notice, endless animations)
- describe_motion(): where the page's motion is, for the failure message of a run that shows none
- motion_claims() / in_flight_motion_claims(): the control of every at-rest claim: the run in flight shows motion
- read_stopped_run() / stopped_run_claims(): the run after Stop (settled within a few seconds, still at rest a moment later, every change
  of its state on the way) and what it breaks
- reattach_claims(): the page does not attach to the run it just stopped (A3)
- wait_for_page(): poll the reading until a condition holds, failing with the last reading
- wait_until(): poll any condition (a process of the turn is up) with the test's heartbeat

[POS]
Used by tests/e2e/test_stop_settles_run_chrome_e2e.py and tests/e2e/test_chat_stop_button_chrome_e2e.py. A run is settled when its row
shows the stop notice and nothing in it moves for good; "moves for good" means a CSS animation that never ends (spinner, pulse), which is
what a run in flight shows. Two things that turn for good are left out: the memory pipeline strip under an answer (its spinner is the
memory extraction that follows a turn, a stopped one too, and lasts as long as that job, not as long as the run) and decoration the user
cannot make out (the cost card's background wave, drawn at 8 percent opacity, turns on every answer that has one, run or no run).
"""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage
from tests.support.e2e_runtime_guard import heartbeat_once

# What a Stop needs before its run reads as settled, and how long the settled run is watched to prove it stays at rest; the gap between
# two readings is short enough to catch a state that lasts a moment.
SETTLE_SECONDS = 5.0
AT_REST_DELAY_SECONDS = 1.5
_SAMPLE_SECONDS = 0.2

# The step the page appends to a run the user stopped, and the banner text under such an answer (English and Chinese locales).
_CANCELLED_STEP_KEY = "agent_cancelled"
_STOP_NOTICE_PATTERN = "Generation stopped|已停止生成"
_MOTION_REPORT_CHARS = 8000

# The memory pipeline strip (write, extract, recall) under an answer: an extraction that is still running after the turn shows a spinner
# there, a job of the memory service that is not part of the run.
_MEMORY_STRIP_SELECTOR = '[data-testid="memory-lifecycle-timeline"]'
# An animation counts as motion of the run only when the elements above it let more than this share of the light through: the cost card's
# background wave sits under a 0.08 (0.05 in the dark theme) layer and turns on every answer that has the card, a stopped one too.
_IMPERCEPTIBLE_OPACITY = 0.1

# The answer of a message as the user sees it is the ``assistant-message`` root that holds the message id: the list wraps each message
# in an element carrying the id and the answer body carries it too, so the id is looked up above the root and inside it. A message the
# list does not render (out of view) has no root and reads as absent.
_ROW_OF_JS = """const idOf = (root) => (root.closest('[data-message-id]') ?? root.querySelector('[data-message-id]'))?.getAttribute('data-message-id') ?? null;
  const rowOf = (messageId) => [...document.querySelectorAll('[data-test-id="assistant-message"]')].find((root) => idOf(root) === messageId) ?? null;"""

_READ_PAGE_JS = f"""(() => {{
  const state = window.__myrmChatStore?.getState?.();
  if (!state) return {{ ready: false, err: 'no-store' }};
  {_ROW_OF_JS}
  const seen = (node) => {{
    let opacity = 1;
    for (let parent = node?.parentElement; parent; parent = parent.parentElement) opacity *= Number(getComputedStyle(parent).opacity);
    return opacity > {_IMPERCEPTIBLE_OPACITY};
  }};
  const endless = (animation) => animation.playState === 'running'
    && animation.effect?.getComputedTiming?.().iterations === Infinity
    && !animation.effect?.target?.closest?.('{_MEMORY_STRIP_SELECTOR}')
    && seen(animation.effect?.target);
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
      reasoningOnly: Boolean(message.reasoning) && !message.content,
      endlessAnimations: row ? row.getAnimations({{ subtree: true }}).filter(endless).map(label) : [],
      stopNoticeShown: row ? /{_STOP_NOTICE_PATTERN}/.test(row.innerText || '') : false,
    }};
  }});
  return {{
    ready: true,
    pageMs: Math.round(performance.now()),
    loading: Boolean(state.loading),
    reducedMotion: window.matchMedia('(prefers-reduced-motion: reduce)').matches,
    runs,
  }};
}})()"""

# Where the page's motion is when a run shows none, or still shows some after a Stop: the start of the run's answer, every animation of
# the document with the answer it sits in (an endless one with the elements above it and the first text around it), every element that
# carries an animation class, and whether the page is visible. An SVG's ``className`` is an animated string, so classes are read from
# the attribute.
_DESCRIBE_MOTION_JS = """((messageId) => {
  __ROW_OF__
  const answerOf = (node) => {
    const root = node?.closest?.('[data-test-id="assistant-message"]');
    return root ? idOf(root) : null;
  };
  const classOf = (node) => String(node?.getAttribute?.('class') ?? '');
  const above = (node) => {
    const chain = [];
    for (let parent = node?.parentElement; parent && chain.length < 4; parent = parent.parentElement) {
      chain.push(`${parent.tagName.toLowerCase()}.${classOf(parent).slice(0, 30)}`);
    }
    return chain;
  };
  const textAround = (node) => {
    for (let parent = node?.parentElement; parent; parent = parent.parentElement) {
      const text = (parent.innerText || '').trim();
      if (text) return text.slice(0, 60);
    }
    return '';
  };
  const row = rowOf(messageId);
  const animations = document.getAnimations().map((animation) => {
    const target = animation.effect?.target;
    const iterations = animation.effect?.getComputedTiming?.().iterations;
    return {
      name: animation.animationName ?? animation.transitionProperty ?? 'animation',
      state: animation.playState,
      iterations: iterations === Infinity ? 'infinite' : (iterations ?? null),
      target: `${target?.tagName?.toLowerCase() ?? '?'}.${classOf(target).slice(0, 40)}`,
      answer: answerOf(target),
      ...(iterations === Infinity ? { above: above(target), textAround: textAround(target) } : {}),
    };
  });
  const classed = [...document.querySelectorAll('[class*="animate-"]')].map((node) => ({
    tag: node.tagName.toLowerCase(),
    classes: classOf(node).split(/\\s+/).filter((name) => name.startsWith('animate-')).join(' '),
    answer: answerOf(node),
  }));
  return {
    visibility: document.visibilityState,
    focused: document.hasFocus(),
    rowText: row ? (row.innerText || '').slice(0, 300) : null,
    rowHtml: row ? row.outerHTML.slice(0, 800) : null,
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
    reasoning_only: bool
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

    @property
    def brief(self) -> str:
        """What a change of this run is read from: status, steps, notice and motion, without the ids."""
        return (
            f"status={self.completion_status} steps={list(self.step_keys)} running={self.running_steps} "
            f"notice={self.stop_notice_shown} moves={list(self.endless_animations)}"
        )


@dataclass(frozen=True)
class PageReading:
    """The chat page at one moment: its clock (ms since the page opened, the clock of its request log), the store's global loading flag
    and one reading per assistant message, oldest first."""

    page_ms: int
    loading: bool
    reduced_motion: bool
    runs: tuple[RunReading, ...]

    @property
    def newest_run_moves(self) -> bool:
        """The newest answer has an animation that never ends: the mark of a run in flight."""
        return bool(self.runs) and bool(self.runs[-1].endless_animations)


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
        reasoning_only=raw.get("reasoningOnly") is True,
        endless_animations=_strings(raw.get("endlessAnimations")),
        stop_notice_shown=raw.get("stopNoticeShown") is True,
    )


def read_page(client: ChromeMcpClient, page: McpPage) -> PageReading:
    """Read the chat store and the rows of its assistant messages in one page evaluation."""
    raw = client.evaluate(page, _READ_PAGE_JS, timeout_sec=15.0)
    assert isinstance(raw, dict) and raw.get("ready") is True, raw
    runs = raw.get("runs")
    assert isinstance(runs, list), raw
    page_ms = raw.get("pageMs")
    return PageReading(
        page_ms=page_ms if isinstance(page_ms, int) else -1,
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


def motion_claims(control: str, reading: PageReading, *, where: str = "") -> list[str]:
    """The control of every at-rest claim: the run in flight shows motion, or "at rest" would prove nothing.

    Returns the claim that breaks (``where`` says where the page's motion is), none when the newest answer moves.
    """
    if reading.newest_run_moves:
        return []
    newest = reading.runs[-1] if reading.runs else None
    claim = (
        f"{control}. the run in flight shows no motion, so nothing below proves a run is at rest "
        f"(reduced_motion={reading.reduced_motion}): {newest}"
    )
    return [f"{claim}; {where}" if where else claim]


def in_flight_motion_claims(client: ChromeMcpClient, page: McpPage, control: str, *, timeout_sec: float) -> list[str]:
    """Give the newest answer ``timeout_sec`` to show motion, then read it once; the claims of ``motion_claims`` when it shows none."""
    with contextlib.suppress(AssertionError):
        wait_for_page(
            client, page, lambda reading: reading.newest_run_moves, what="newest run shows motion", timeout_sec=timeout_sec
        )
    reading = read_page(client, page)
    where = "" if reading.newest_run_moves or not reading.runs else describe_motion(client, page, reading.runs[-1].message_id)
    return motion_claims(control, reading, where=where)


@dataclass(frozen=True)
class StoppedRun:
    """The newest run after Stop: its last reading, the seconds from the press until it first read settled, each change it went through,
    and where the page's motion was the first time the run moved after the press (empty when it never did)."""

    run: RunReading
    settled_after: float
    changes: tuple[str, ...]
    motion_where: str = ""

    @property
    def summary(self) -> str:
        where = f"; motion after Stop first seen at: {self.motion_where}" if self.motion_where else ""
        return f"settled {self.settled_after:.2f}s after Stop; changes after Stop: {' | '.join(self.changes)}{where}"


def read_stopped_run(client: ChromeMcpClient, page: McpPage, *, pressed_at: float) -> StoppedRun:
    """The newest run after the user pressed Stop at ``pressed_at`` (``time.monotonic()``), read until it has stayed at rest.

    Reads every ``_SAMPLE_SECONDS``: up to ``SETTLE_SECONDS`` for the run to settle (``settled_after`` is the seconds from the press to
    that, the whole wait when it did not), then ``AT_REST_DELAY_SECONDS`` more. The last reading is the run. Each change of what a
    reading shows (the run and the store's loading flag) is kept with its time and the page's clock (the clock of its request log), so
    a state that lasts a moment is not lost; the first time the run still moves, where the page's motion is is kept too.
    """
    changes: list[str] = []
    last_state = ""
    motion_where = ""

    def read_newest() -> RunReading:
        nonlocal last_state, motion_where
        heartbeat_once()
        reading = read_page(client, page)
        assert reading.runs, "no answer on the page after Stop"
        run = reading.runs[-1]
        if run.endless_animations and not motion_where:
            motion_where = describe_motion(client, page, run.message_id)
        state = f"loading={reading.loading} {run.brief}"
        if state != last_state:
            last_state = state
            changes.append(f"+{time.monotonic() - pressed_at:.2f}s (page {reading.page_ms}ms) {state}")
        return run

    run = read_newest()
    deadline = time.monotonic() + SETTLE_SECONDS
    while not run.settled and time.monotonic() < deadline:
        time.sleep(_SAMPLE_SECONDS)
        run = read_newest()
    settled_after = time.monotonic() - pressed_at
    rest_until = time.monotonic() + AT_REST_DELAY_SECONDS
    while time.monotonic() < rest_until:
        time.sleep(_SAMPLE_SECONDS)
        run = read_newest()
    return StoppedRun(run, settled_after, tuple(changes), motion_where)


def stopped_run_claims(stopped: StoppedRun) -> list[str]:
    """The claims a stopped run breaks: it reads as cancelled (A1) and nothing in its row moves (A2); each says how the run changed."""
    claims: list[str] = []
    if not stopped.run.marked_cancelled:
        claims.append(f"A1. the stopped run is not marked cancelled: {stopped.run}; {stopped.summary}")
    if stopped.run.endless_animations:
        claims.append(f"A2. the stopped run still moves: {stopped.run.endless_animations}; {stopped.summary}")
    return claims


def reattach_claims(origins: object) -> list[str]:
    """The claim a page breaks that attaches to the run it has just stopped (A3).

    The server's snapshot of a run that is still winding down has no cancelled step, so an attach hands the page a run that reads as
    running again. ``origins`` is what the page recorded of its attach requests since the Stop (``attach_origins``): none is the claim
    kept; a spy that is gone (the document was replaced) proves nothing and is reported with the claim.
    """
    return [] if origins == [] else [f"A3. the page attached to the run it had just stopped: {origins}"]
