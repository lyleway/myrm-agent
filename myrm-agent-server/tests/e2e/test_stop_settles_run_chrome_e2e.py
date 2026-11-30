"""Chrome E2E: the user presses the page's Stop on a run that executes a tool, then sends the next message; the stopped answer settles and stays at rest.

The user types one message into the composer and presses send. The model answers with one shell step that holds for two minutes. The
user presses Stop once the step runs. The answer then reads as stopped: its row shows the stop notice, its run carries one cancelled
step and the ``cancelled`` completion status, and nothing in it moves any more (no spinner, no pulsing dot). The user then sends a second
message in the same page, which starts a second run that holds the same way. While that run is in flight the first answer stays at rest
and only the newest answer moves. A final Stop settles the second answer the same way.

The model is a scripted OpenAI-compatible endpoint: what is under test is the page, which does not depend on what the model says, and
the script makes the long step deterministic. The backend, the agent, the shell step and the page are the real ones; every action of the
user (type, send, Stop) goes through the page.

Every claim is checked and all violations are reported together, so one run of the test against an older page shows which claims it breaks.
A page that shows no motion while a run is in flight cannot show that a settled run is at rest, so that case is claim P1: it is reported
with where the page's motion is, and the scenario goes on so that the other readings are kept.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_stop_settles_run_chrome_e2e.py
"""

from __future__ import annotations

import contextlib
import os
import signal
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.support import fetch_chat_messages  # noqa: E402

from tests.support.chrome_chat_page_observe import wait_until_not_streaming  # noqa: E402
from tests.support.chrome_chat_page_stop import press_stop  # noqa: E402
from tests.support.chrome_mcp_e2e import (  # noqa: E402
    ChromeMcpClient,
    McpPage,
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
)
from tests.support.chrome_run_settle import (  # noqa: E402
    PageReading,
    describe_motion,
    read_page,
    wait_for_page,
    wait_until,
)
from tests.support.chrome_skill_hooks_composer import (  # noqa: E402
    agent_bound,
    describe_page,
    drive_chat_turn,
    send_composer_text,
)
from tests.support.chrome_skill_hooks_live_e2e import BASH_TOOL, new_agent_chat, setup_auto_approving_agent  # noqa: E402
from tests.support.chrome_skill_hooks_observe import wait_user_message_persisted  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger  # noqa: E402
from tests.support.marked_command_lines import processes_with_marker  # noqa: E402
from tests.support.scripted_openai_endpoint import MODEL_ID, ChatRequest, Reply, ScriptedOpenAIEndpoint  # noqa: E402
from tests.support.tool_order_probe import stored_stop_reason  # noqa: E402

_AGENT_TOOLS = ("code_execute",)
_AGENT_SYSTEM_PROMPT = "You run shell commands with the shell tool when the user asks."
_FIRST_ASK = "First request: hold this run open."
_SECOND_ASK = "Second request: hold this run open too."
_HOLD_SECONDS = 120
_STEP_START_SECONDS = 120.0
_MOTION_SECONDS = 60.0
_SETTLE_SECONDS = 5.0
# What the transitions that end with a Stop need before nothing is left moving.
_AT_REST_DELAY_SECONDS = 1.5
_STORED_TURN_SECONDS = 60.0
_NEXT_RUN_SAMPLES = 3
_SAMPLE_GAP_SECONDS = 1.0


def _trace(stage: str, detail: object) -> None:
    print(f"E2E_STOP_SETTLE_{stage}: {detail}", flush=True)


@dataclass
class _HoldingStep:
    """The shell step each ask runs: the holding script of the chat's workspace, tagged per ask so the test finds that step's process."""

    markers: dict[str, str]
    script: Path | None = None

    def command(self, ask: str) -> str:
        assert self.script is not None, "the workspace is seeded before the first message is sent"
        return f"python3 {self.script} {self.markers[ask]}"


def _script_for(step: _HoldingStep) -> Callable[[ChatRequest], Reply]:
    """The model: each ask of the agent run gets one holding shell step; any other request (title, suggestions) a short answer."""

    def script(request: ChatRequest) -> Reply:
        if BASH_TOOL not in request.tool_names:
            return Reply(text="ok")
        if request.messages and request.messages[-1].get("role") == "tool":
            return Reply(text="The step ended.")
        ask = _SECOND_ASK if _SECOND_ASK in request.last_user_text else _FIRST_ASK
        tool_args: dict[str, object] = {
            "reason": "hold the run open",
            "command": step.command(ask),
            "timeout": 300,
            "yield_after_seconds": 0,
        }
        return Reply(tool_name=BASH_TOOL, tool_args=tool_args)

    return script


def _kill(marker: str) -> None:
    for pid in processes_with_marker(marker):
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)


def _stored_reason(chat_id: str, *, api_base: str, answers: int) -> str | None:
    """The reason the chat stored as the end of its latest answer, once the server's run ended and ``answers`` answers are stored."""
    deadline = time.monotonic() + _STORED_TURN_SECONDS
    while time.monotonic() < deadline:
        messages = fetch_chat_messages(chat_id, api_url=api_base)
        if sum(1 for message in messages if message.get("role") == "assistant") >= answers:
            reason = stored_stop_reason(messages)
            if reason is not None:
                return reason
        time.sleep(2.0)
    return None


def _newest_moves(reading: PageReading) -> bool:
    return bool(reading.runs) and bool(reading.runs[-1].endless_animations)


def _running(reading: PageReading, *, runs: int) -> bool:
    """``runs`` answers on the page and the newest one is still being written."""
    return len(reading.runs) == runs and reading.loading


class _StopScenario:
    """What the user does once the first message is sent: Stop, send the next message, Stop again. Each claim that fails is recorded."""

    def __init__(self, chat_id: str, markers: dict[str, str]) -> None:
        self.chat_id = chat_id
        self.markers = markers
        self.api_base = get_e2e_api_url()
        self.claims: list[str] = []

    def claim(self, holds: bool, text: str) -> None:
        if not holds:
            self.claims.append(text)

    def __call__(self, client: ChromeMcpClient, page: McpPage) -> None:
        try:
            self._stop_first_run(client, page)
            self._send_next_message(client, page)
            self._read_while_next_run_moves(client, page)
            self._stop_next_run(client, page)
        except AssertionError as failure:
            raise AssertionError(f"{failure}; claims so far: {self.claims}; {describe_page(client, page)}") from failure

    def _step_started(self, ask: str, *, what: str) -> None:
        wait_until(lambda: bool(processes_with_marker(self.markers[ask])), what=what, timeout_sec=_STEP_START_SECONDS)

    def _expect_motion(self, client: ChromeMcpClient, page: McpPage, control: str, message_id: str) -> None:
        """The control of the claims below: a run in flight shows motion, or "at rest" would prove nothing. A miss is recorded with where
        the page's motion is, and the scenario goes on so the other readings are not lost."""
        with contextlib.suppress(AssertionError):
            wait_for_page(client, page, _newest_moves, what="newest run shows motion", timeout_sec=_MOTION_SECONDS)
        reading = read_page(client, page)
        run = next((run for run in reading.runs if run.message_id == message_id), None)
        _trace("LIVE", f"{control} reduced_motion={reading.reduced_motion} run={run}")
        if run is None or not run.endless_animations:
            where = describe_motion(client, page, message_id)
            self.claims.append(
                f"{control}. the run in flight shows no motion, so nothing below proves a run is at rest: {run}; {where}"
            )

    def _stop_first_run(self, client: ChromeMcpClient, page: McpPage) -> None:
        self._step_started(_FIRST_ASK, what="first shell step started")
        live = wait_for_page(client, page, lambda r: _running(r, runs=1), what="first run in flight", timeout_sec=_MOTION_SECONDS)
        self._expect_motion(client, page, "P1", live.runs[0].message_id)

        pressed_at = time.monotonic()
        press_stop(client, page, require_controller=False)
        wait_until_not_streaming(client, page)
        with contextlib.suppress(AssertionError):
            wait_for_page(client, page, lambda r: r.runs[0].settled, what="first run settles", timeout_sec=_SETTLE_SECONDS)
        settled_after = time.monotonic() - pressed_at
        time.sleep(_AT_REST_DELAY_SECONDS)
        stopped = read_page(client, page).runs[0]
        _trace("STOPPED", f"settled_after={settled_after:.2f}s reading={stopped}")
        self.claim(stopped.marked_cancelled, f"A1. the stopped run is not marked cancelled: {stopped}")
        self.claim(not stopped.endless_animations, f"A2. the stopped run still moves: {stopped.endless_animations}")
        reason = _stored_reason(self.chat_id, api_base=self.api_base, answers=1)
        _trace("STORED_REASON", reason)
        self.claim(reason == "user_cancelled", f"the server stored {reason!r} as the end of the stopped turn")

    def _send_next_message(self, client: ChromeMcpClient, page: McpPage) -> None:
        # The server may still be releasing the stopped run for a moment; the page retries the send until it is accepted.
        wire = send_composer_text(client, page, _SECOND_ASK)
        wait_user_message_persisted(self.chat_id, self.api_base, wire)
        self._step_started(_SECOND_ASK, what="second shell step started")
        wait_for_page(client, page, lambda r: _running(r, runs=2), what="second run in flight", timeout_sec=_MOTION_SECONDS)

    def _read_while_next_run_moves(self, client: ChromeMcpClient, page: McpPage) -> None:
        for sample in range(_NEXT_RUN_SAMPLES):
            runs = read_page(client, page).runs
            assert len(runs) == 2, runs
            earlier, newest = runs
            _trace("NEXT_RUN", f"sample={sample} earlier={earlier.endless_animations} newest={newest.endless_animations}")
            self.claim(not earlier.endless_animations, f"B1. the earlier answer moves while the next answer runs: {earlier}")
            self.claim(
                earlier.marked_cancelled, f"B2. the earlier answer lost its stopped state while the next answer runs: {earlier}"
            )
            self.claim(bool(newest.endless_animations), f"B3. the newest answer shows no motion while it runs: {newest}")
            time.sleep(_SAMPLE_GAP_SECONDS)

    def _stop_next_run(self, client: ChromeMcpClient, page: McpPage) -> None:
        press_stop(client, page, require_controller=False)
        wait_until_not_streaming(client, page)
        time.sleep(_AT_REST_DELAY_SECONDS)
        runs = read_page(client, page).runs
        _trace("NEXT_STOPPED", f"runs={runs}")
        self.claim(all(run.settled for run in runs), f"C. a run is not settled after the last Stop: {runs}")


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="STANDARD", private_reason="global_write_non_namespace"
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_stopped_run_settles_and_stays_at_rest_while_the_next_answer_runs(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id = uuid.uuid4().hex[:8]
    step = _HoldingStep({_FIRST_ASK: f"E2E_SETTLE_{run_id}_ONE", _SECOND_ASK: f"E2E_SETTLE_{run_id}_TWO"})
    endpoint = ScriptedOpenAIEndpoint(_script_for(step))
    try:
        # The live provider seeding follows these keys of the process environment: the runtime's default models become the scripted route.
        for prefix in ("BASIC", "LITE"):
            monkeypatch.setenv(f"{prefix}_BASE_URL", endpoint.base_url)
            monkeypatch.setenv(f"{prefix}_MODEL", f"scripted/{MODEL_ID}")
            monkeypatch.setenv(f"{prefix}_API_KEY", "scripted-key")
        agent_id = setup_auto_approving_agent(e2e_resource_ledger, _AGENT_SYSTEM_PROMPT, _AGENT_TOOLS)
        probe = new_agent_chat(tmp_path, e2e_resource_ledger, "settle", agent_id)
        _trace("READY", f"agent={agent_id} chat={probe.chat_id}")
        # The shell tool runs what is in the chat's workspace, so the holding script is written there.
        seeded = http_json(
            "POST", f"{get_e2e_api_url()}/api/v1/chats/test/seed-file-edit-batch-workspace?chat_id={probe.chat_id}"
        )
        assert isinstance(seeded, dict) and str(seeded.get("chat_id")) == probe.chat_id, seeded
        step.script = Path(str(seeded["file_path"])).parent / "hold.py"
        step.script.write_text(f"import time\n\ntime.sleep({_HOLD_SECONDS})\n", encoding="utf-8")
        scenario = _StopScenario(probe.chat_id, step.markers)
        drive_chat_turn(
            get_e2e_ui_url(),
            probe,
            _FIRST_ASK,
            invoke_skill=False,
            before_send=agent_bound(agent_id),
            while_open=scenario,
        )
        assert not scenario.claims, "\n".join(scenario.claims)
    finally:
        for marker in step.markers.values():
            _kill(marker)
        endpoint.close()
