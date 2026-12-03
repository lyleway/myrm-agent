"""Chrome LIVE_AGENT E2E: what the chat page's subagent panel shows while eight delegations of one message outnumber the manager's five slots.

The user types one message into the composer and presses send. It asks, in one response, for eight ``delegate_task_tool`` calls, one per
chore, each to a chore worker (a subagent type the chat holds) whose job is one shell step that holds for a while. The manager runs five
children at a time, and the shell tool starts one step at a time across the workers, so five workers hold slots while three delegations
wait for one. The page learns of the five from the stream (their start is announced when they get a slot); the three that wait reach it
only as rows of the server's snapshots. The panel is the store behind the subagent dashboard and the dashboard's trigger button, which
spins while a node runs.

Three nodes:

- stop: the user presses the page's Stop with five workers running and three waiting. Afterwards the answer reads as stopped (the stop
  notice, one cancelled step, nothing moving), the panel shows eight cancelled nodes (none still running, none finished) and its trigger
  no longer spins, the server lists the same eight cancelled, no waiting delegation started a shell step, the chat stored the turn as
  stopped by the user and no process of the turn is alive.
- drain: no Stop. The waiting delegations start as slots free; the panel ends with eight completed nodes and a trigger at rest.
- detached: the same eight chores asked for without waiting. The turn ends once the receipts are in, long before the waiting three get a
  slot, so their starts are announced to nobody; the panel still ends with eight completed nodes and a trigger at rest.

Every claim is checked and all violations are reported together. A turn counts only when the model made all eight calls in one message
(and, where the slots are held, five workers were announced); otherwise a new chat is tried, and none counting fails the test.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_delegation_queue_panel_chrome_e2e.py
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.support import fetch_chat_messages  # noqa: E402

from tests.support.chrome_chat_page_observe import wait_until_not_streaming, wait_until_the_turn_ends  # noqa: E402
from tests.support.chrome_chat_page_stop import press_stop  # noqa: E402
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, get_e2e_ui_url, http_json  # noqa: E402
from tests.support.chrome_run_settle import PageReading, read_page, read_stopped_run, stopped_run_claims, wait_until  # noqa: E402
from tests.support.chrome_skill_hooks_composer import agent_bound, describe_page, drive_chat_turn  # noqa: E402
from tests.support.chrome_skill_hooks_live_e2e import SkillChat, new_agent_chat, setup_auto_approving_agent  # noqa: E402
from tests.support.chrome_subagent_panel import (  # noqa: E402
    PanelReading,
    poll_panel,
    read_panel,
    read_updates,
    wait_for_announced_workers,
)
from tests.support.delegation_chores import AGENT_SYSTEM_PROMPT, DELEGATE_TOOL, chore_prompt, worker_types  # noqa: E402
from tests.support.delegation_server_view import shell_log, status_counts, subagent_rows, worker_replies  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger, heartbeat_once  # noqa: E402
from tests.support.live_attempt_budget import another_attempt_fits  # noqa: E402
from tests.support.marked_command_lines import processes_with_marker  # noqa: E402
from tests.support.tool_order_probe import (  # noqa: E402
    STEP_LOG_NAME,
    delegation_receipts_in,
    delegation_refusals_in,
    read_steps,
    started_tags,
    step_script,
    stored_stop_reason,
)

_CHORE_LETTERS = "ABCDEFGH"
# The manager's concurrency slots: the delegations past them wait.
_SLOTS = 5
_STOP_HOLD_SECONDS = 120
_DRAIN_HOLD_SECONDS = 8
_SLOTS_FULL_SECONDS = 150.0
# The model makes its eight calls together, in one message: when the page's count of them has stood short of eight for this long, the
# model did not make them all, and waiting on for workers it never asked for only holds up the next attempt.
_FAN_OUT_STALL_SECONDS = 40.0
# A worker's first model call decides on its shell step; on a loaded host that takes a while.
_FIRST_STEP_SECONDS = 150.0
# Long enough for a worker the manager should have held back to show itself, and short of the first step ending.
_QUEUE_SETTLE_SECONDS = 4.0
_TURN_SECONDS = 330.0
_WORKERS_END_SECONDS = 240.0
# What the page is given, after the server has settled, to show it: the dashboard learns of the end from the app's event channel.
_PANEL_SETTLE_SECONDS = 30.0
_STORED_TURN_SECONDS = 60.0
_MAX_ATTEMPTS = 5
# Another attempt only starts when it is expected to end inside this, short of the test's own timeout.
_TEST_BUDGET_SECONDS = 540.0


def _trace(stage: str, detail: object) -> None:
    print(f"E2E_DELEGATION_PANEL_{stage}: {detail}", flush=True)


@dataclass(frozen=True)
class Scenario:
    """One node's turn: how long every shell step holds, whether the delegations wait for their workers, and whether the user stops."""

    name: str
    hold_seconds: float
    wait: bool
    stop: bool


_STOP = Scenario("stop", _STOP_HOLD_SECONDS, wait=True, stop=True)
_DRAIN = Scenario("drain", _DRAIN_HOLD_SECONDS, wait=True, stop=False)
_DETACHED = Scenario("detached", _DRAIN_HOLD_SECONDS, wait=False, stop=False)


def _delegations_on(reading: PageReading) -> int:
    """The delegation steps the newest answer holds: one per ``delegate_task_tool`` call the model made."""
    return sum(1 for key in reading.runs[-1].step_keys if key.startswith(DELEGATE_TOOL)) if reading.runs else 0


def _server_statuses(chat_id: str) -> dict[str, int]:
    """What the server lists for the chat's subagents (what the page's snapshots carry), counted by status."""
    return status_counts(subagent_rows(chat_id))


def _stored_stop_reason(chat_id: str) -> str | None:
    """The reason the chat stored as the end of its latest answer, once the server's run has ended and stored it."""
    deadline = time.monotonic() + _STORED_TURN_SECONDS
    while time.monotonic() < deadline:
        reason = stored_stop_reason(fetch_chat_messages(chat_id, api_url=get_e2e_api_url()))
        if reason is not None:
            return reason
        heartbeat_once()
        time.sleep(2.0)
    return None


class _PanelScenario:
    """What the user does and watches once the message is sent; each claim that fails is recorded, and ``conclusive`` says whether the
    turn had the shape the claims need."""

    def __init__(self, probe: SkillChat, script: Path, scenario: Scenario) -> None:
        self.probe = probe
        self.script = script
        self.log = script.with_name(STEP_LOG_NAME)
        self.scenario = scenario
        self.claims: list[str] = []
        self.conclusive = False
        self.turn_seconds = 0.0

    def claim(self, holds: bool, text: str) -> None:
        if not holds:
            self.claims.append(text)

    def __call__(self, client: ChromeMcpClient, page: McpPage) -> None:
        started = time.monotonic()
        try:
            read_updates(client, page)
            self._watch(client, page)
        except AssertionError as failure:
            raise AssertionError(
                f"{failure}; claims so far: {self.claims}; {self._where_it_stood(client, page)}; {describe_page(client, page)}"
            ) from failure
        finally:
            self.turn_seconds = time.monotonic() - started

    def _where_it_stood(self, client: ChromeMcpClient, page: McpPage) -> str:
        """The shell steps, the server's subagent list, the panel and what each delegation came back with, for a failure to carry."""
        try:
            receipts = delegation_receipts_in(fetch_chat_messages(self.probe.chat_id, api_url=get_e2e_api_url()))
            return (
                f"shell steps started {started_tags(self.log)}, finished {[step.tag for step in read_steps(self.log)]}; "
                f"server: {_server_statuses(self.probe.chat_id)}; panel: {read_panel(client, page).brief}; receipts: {receipts}; "
                f"worker replies: {worker_replies(subagent_rows(self.probe.chat_id))}; shell log: {shell_log(self.probe.log_offset)}"
            )
        except (AssertionError, OSError, ValueError, KeyError) as unreadable:
            return f"state unreadable: {unreadable!r}"

    def _watch(self, client: ChromeMcpClient, page: McpPage) -> None:
        if self.scenario.wait:
            full = self._hold_the_slots(client, page)
            if self.scenario.stop or not self.conclusive:
                self._stop(client, page, full)
                return
        else:
            wait_until_the_turn_ends(self.probe, timeout_sec=_TURN_SECONDS)
            self.conclusive = _delegations_on(read_page(client, page)) == len(_CHORE_LETTERS)
            if not self.conclusive:
                return
        self._end(client, page)

    def _hold_the_slots(self, client: ChromeMcpClient, page: McpPage) -> PanelReading:
        """Wait until five workers were announced to the page, one of them is in its shell step and the waiting ones have had time to show
        themselves; read the panel. A model that made fewer than eight calls never asked for five workers: that turn does not count.

        The shell tool runs one step at a time across the workers, so with one step running no other can start until it ends: a step
        that starts after the user's Stop is then the Stop being ignored, not a step that was already on its way when it was pressed.
        """
        full, announced = wait_for_announced_workers(
            client,
            page,
            workers=_SLOTS,
            made_calls=lambda: _delegations_on(read_page(client, page)),
            expected_calls=len(_CHORE_LETTERS),
            timeout_sec=_SLOTS_FULL_SECONDS,
            stall_sec=_FAN_OUT_STALL_SECONDS,
        )
        if not announced:
            _trace(
                f"{self.scenario.name.upper()}_SLOTS_EMPTY",
                f"delegations={_delegations_on(read_page(client, page))} panel: {full.brief}; "
                f"server: {_server_statuses(self.probe.chat_id)}",
            )
            return full
        wait_until(
            lambda: bool(started_tags(self.log)),
            what="a worker's shell step started",
            timeout_sec=_FIRST_STEP_SECONDS,
        )
        time.sleep(_QUEUE_SETTLE_SECONDS)
        full = read_panel(client, page)
        delegations = _delegations_on(read_page(client, page))
        self.conclusive = delegations == len(_CHORE_LETTERS) and full.announced >= _SLOTS
        _trace(
            f"{self.scenario.name.upper()}_SLOTS_FULL",
            f"delegations={delegations} panel: {full.brief}; server: {_server_statuses(self.probe.chat_id)}",
        )
        self.claim(
            full.announced == _SLOTS,
            f"S0. {full.announced} workers announced to the page, the manager has {_SLOTS} slots: {full.brief}",
        )
        return full

    def _stop(self, client: ChromeMcpClient, page: McpPage, full: PanelReading) -> None:
        """The user presses Stop with the slots full; then the page, the panel, the shell steps and the stored turn are read."""
        steps_before = len(set(started_tags(self.log)))
        updates_before = read_updates(client, page)
        pressed_at = time.monotonic()
        press_stop(client, page, require_controller=False)
        wait_until_not_streaming(client, page)
        stopped = read_stopped_run(client, page, pressed_at=pressed_at)
        _trace("STOPPED", f"reading={stopped.run}; {stopped.summary}")
        self.claims.extend(stopped_run_claims(stopped))
        after, settled_after = poll_panel(client, page, lambda p: p.at_rest, timeout_sec=_PANEL_SETTLE_SECONDS)
        updates_after = read_updates(client, page)
        _trace(
            "PANEL_AFTER_STOP",
            f"settled_after={settled_after} panel: {after.brief}; server: {_server_statuses(self.probe.chat_id)}; "
            f"page updates before Stop: {updates_before.brief}, now: {updates_after.brief}",
        )
        self.claim(
            settled_after is not None,
            f"S1. {_PANEL_SETTLE_SECONDS:.0f}s after Stop the panel still shows {after.running} subagents running (trigger spins: "
            f"{after.trigger_spins}); was {full.brief}, now {after.brief}; the page received {updates_after.count - updates_before.count} "
            f"subagent updates since Stop ({updates_after.brief})",
        )
        self.claim(
            len(set(started_tags(self.log))) == steps_before,
            f"S2. a shell step started after Stop: {started_tags(self.log)} (was {steps_before})",
        )
        server = _server_statuses(self.probe.chat_id)
        self.claim(
            set(server) == {"cancelled"}, f"S3. the server's list of subagents after Stop is not eight cancelled ones: {server}"
        )
        reason = _stored_stop_reason(self.probe.chat_id)
        self.claim(reason == "user_cancelled", f"S4. the chat stored {reason!r} as the end of the stopped turn")
        self.claim(
            processes_with_marker(str(self.script)) == [],
            f"S5. processes of the turn are alive after Stop: {processes_with_marker(str(self.script))}",
        )
        self.claim(
            after.statuses == {"cancelled": len(_CHORE_LETTERS)},
            f"S6. the panel shows the stopped workers as {after.statuses}, not as eight cancelled ones: {after.brief}",
        )

    def _end(self, client: ChromeMcpClient, page: McpPage) -> None:
        """The turn runs out without a Stop: every worker finishes its step, and the panel then shows eight completed nodes."""
        wait_until_the_turn_ends(self.probe, timeout_sec=_TURN_SECONDS)
        wait_until(
            lambda: len(read_steps(self.log)) == len(_CHORE_LETTERS),
            what="every worker's shell step finished",
            timeout_sec=_WORKERS_END_SECONDS,
        )
        wait_until(
            lambda: _server_statuses(self.probe.chat_id) == {"completed": len(_CHORE_LETTERS)},
            what="the server lists all eight subagents as completed",
            timeout_sec=_PANEL_SETTLE_SECONDS,
        )
        final, settled_after = poll_panel(
            client,
            page,
            lambda p: p.at_rest and p.statuses == {"completed": len(_CHORE_LETTERS)},
            timeout_sec=_PANEL_SETTLE_SECONDS,
        )
        _trace(
            f"{self.scenario.name.upper()}_PANEL_AT_END",
            f"settled_after={settled_after} panel: {final.brief}; page updates: {read_updates(client, page).brief}",
        )
        self.claim(
            len(final.nodes) == len(_CHORE_LETTERS), f"D1. the panel lists {len(final.nodes)} subagents, not eight: {final.brief}"
        )
        self.claim(
            final.statuses == {"completed": len(_CHORE_LETTERS)},
            f"D2. {_PANEL_SETTLE_SECONDS:.0f}s after the server listed all eight as completed, the panel shows {final.statuses}",
        )
        self.claim(not final.trigger_spins, f"D3. the dashboard's trigger still spins at the end: {final.brief}")
        refusals = delegation_refusals_in(
            json.dumps(fetch_chat_messages(self.probe.chat_id, api_url=get_e2e_api_url()), ensure_ascii=False)
        )
        self.claim(refusals == [], f"D4. a delegation was refused, stopped or cut: {refusals}")
        self.claim(
            processes_with_marker(str(self.script)) == [],
            f"D5. processes of the turn are alive at the end: {processes_with_marker(str(self.script))}",
        )


def _kill_leftovers(script: Path) -> None:
    for pid in processes_with_marker(str(script)):
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)


def _attempt(tmp_path: Path, ledger: E2EResourceLedger, agent_id: str, scenario: Scenario, attempt: int) -> _PanelScenario:
    """Send the eight delegations from the composer of a new chat and watch the panel."""
    api_base = get_e2e_api_url()
    probe = new_agent_chat(tmp_path, ledger, f"delegpanel{attempt}", agent_id, ephemeral_subagents=worker_types())
    # The shell tool runs what is in the chat's workspace, so the step program is written there.
    seeded = http_json("POST", f"{api_base}/api/v1/chats/test/seed-file-edit-batch-workspace?chat_id={probe.chat_id}")
    assert isinstance(seeded, dict) and str(seeded.get("chat_id")) == probe.chat_id, seeded
    script = Path(str(seeded["file_path"])).parent / "step.py"
    script.write_text(step_script({letter: scenario.hold_seconds for letter in _CHORE_LETTERS}), encoding="utf-8")
    run = _PanelScenario(probe, script, scenario)
    try:
        drive_chat_turn(
            get_e2e_ui_url(),
            probe,
            chore_prompt(script, _CHORE_LETTERS, wait=scenario.wait),
            invoke_skill=False,
            before_send=agent_bound(agent_id),
            while_open=run,
        )
    finally:
        _kill_leftovers(script)
    return run


def _conclusive_run(tmp_path: Path, ledger: E2EResourceLedger, scenario: Scenario) -> _PanelScenario:
    """The first attempt whose turn had the shape the claims need; the test fails, rather than passes, when none did."""
    test_started = time.monotonic()
    agent_id = setup_auto_approving_agent(ledger, AGENT_SYSTEM_PROMPT, ("code_execute",))
    inconclusive: list[_PanelScenario] = []
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        run = _attempt(tmp_path, ledger, agent_id, scenario, attempt)
        _trace(f"{scenario.name.upper()}_ATTEMPT", f"attempt={attempt} conclusive={run.conclusive} claims={run.claims}")
        if run.conclusive:
            return run
        inconclusive.append(run)
        if not another_attempt_fits(time.monotonic() - test_started, run.turn_seconds, budget_seconds=_TEST_BUDGET_SECONDS):
            break
    pytest.fail(f"no turn made all eight calls in one message with the slots held: {[run.claims for run in inconclusive]}")


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_stop_with_five_workers_running_and_three_waiting_leaves_no_subagent_running_on_the_page(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    run = _conclusive_run(tmp_path, e2e_resource_ledger, _STOP)

    assert not run.claims, "\n".join(run.claims)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_the_panel_shows_all_eight_subagents_completed_once_the_waiting_ones_have_run(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    run = _conclusive_run(tmp_path, e2e_resource_ledger, _DRAIN)

    assert not run.claims, "\n".join(run.claims)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_the_panel_shows_all_eight_detached_subagents_completed_though_the_turn_ended_before_the_waiting_ones_started(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    run = _conclusive_run(tmp_path, e2e_resource_ledger, _DETACHED)

    assert not run.claims, "\n".join(run.claims)
