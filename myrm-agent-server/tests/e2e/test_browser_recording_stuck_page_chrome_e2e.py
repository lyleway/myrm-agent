"""Chrome LIVE E2E: pressing record on a page that is stuck in a script loop is refused in time, and the run goes on.

Real business flow, the user's side entirely through the page:

    the agent opens a page that, a few seconds after it loaded, enters an endless script loop
    -> the chat shows the browser -> the user opens the recording control and presses start
    -> the server asks the page to take the capture binding, and the stuck page never answers
    -> when the start budget runs out the server answers with an error
    -> the control offers a start again and shows why -> the run is still in flight
    -> the user stops it, and the run ends although its page is stuck.

The model's one call (open the lab page) is scripted and its answer comes only after it has thought for a while: a run
holds its browser session open only while it is in flight, and the recording route finds that session, so the run has to
be in flight while the user presses start. The browser, the server, the agent, the tool and the page are the real ones.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_browser_recording_stuck_page_chrome_e2e.py
"""

from __future__ import annotations

import re
import time
from pathlib import Path

import pytest
from myrm_agent_harness.toolkits.browser.action_capture.capture_bridge import ATTACH_BUDGET_S

from tests.support.chrome_browser_recording import open_recording_panel, press_start_recording, wait_for_refused_start
from tests.support.chrome_chat_page_observe import last_completion_status, turn_state, wait_until_the_turn_ends
from tests.support.chrome_chat_page_stop import press_stop
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, get_e2e_ui_url
from tests.support.chrome_run_settle import wait_until
from tests.support.chrome_skill_hooks_composer import agent_bound, describe_page, drive_chat_turn
from tests.support.chrome_skill_hooks_live_e2e import SkillChat, new_agent_chat, setup_auto_approving_agent
from tests.support.chrome_skill_hooks_observe import backend_log_since
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.scripted_tool_call_model import ScriptedToolCallModel
from tests.support.stuck_page_lab import StuckPageLab

_NAVIGATE_TOOL = "browser_navigate_tool"
_AGENT_SYSTEM_PROMPT = "You open the page the user names with the browser."
_ASK = "Open the page."
# Long enough for the page to open and get stuck, for the user to open the panel and press start, and for the server to
# give up on the page.
_THINK_FOR_SEC = 150.0
_PAGE_STUCK_TIMEOUT_SEC = 90.0
# The server answers once the start budget has run out; the window is three budgets wide, for the UI to catch up.
_REFUSAL_TIMEOUT_SEC = ATTACH_BUDGET_S * 3
_TURN_ENDS_TIMEOUT_SEC = 90.0


def _trace(stage: str, detail: object) -> None:
    print(f"E2E_RECORDING_STUCK_{stage}: {detail}", flush=True)


def _model_calls_of_the_agent(model: ScriptedToolCallModel) -> list[str]:
    """Each call the agent made to the model: the roles of the conversation it sent, newest last."""
    return [
        "/".join(str(message.get("role")) for message in request.messages)
        for request in model.requests
        if _NAVIGATE_TOOL in request.tool_names
    ]


def _what_the_run_did(model: ScriptedToolCallModel, probe: SkillChat, lab: StuckPageLab) -> str:
    """For a failure message: what the model was asked, which pages the browser asked the lab for, and what the backend logged."""
    log = backend_log_since(get_e2e_api_url(), probe.log_offset, limit=100_000)
    browser_lines = [
        line[:300] for line in log.splitlines() if re.search(r"browser|navigat|ssrf|SECURITY|Traceback|ERROR", line, re.I)
    ]
    return (
        f"model calls of the agent: {_model_calls_of_the_agent(model)}\n"
        f"pages the browser asked the lab for: {lab.requested_paths()}\n"
        "backend log, browser and error lines:\n" + "\n".join(browser_lines[-40:])
    )


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_recording_started_on_a_stuck_page_is_refused_in_time_and_the_run_goes_on(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    seen: dict[str, object] = {}

    with (
        StuckPageLab() as lab,
        ScriptedToolCallModel(
            _NAVIGATE_TOOL, {"url": lab.url}, lambda _opened: "The page is open.", think_for=_THINK_FOR_SEC
        ) as model,
    ):
        agent_id = setup_auto_approving_agent(e2e_resource_ledger, _AGENT_SYSTEM_PROMPT, ("browser",))
        probe = new_agent_chat(tmp_path, e2e_resource_ledger, "recstuck", agent_id)

        def press_record_on_the_stuck_page(client: ChromeMcpClient, page: McpPage) -> None:
            try:
                wait_until(lab.is_stuck, what="the page never reported that it is stuck", timeout_sec=_PAGE_STUCK_TIMEOUT_SEC)
                open_recording_panel(client, page)
            except AssertionError as failure:
                pytest.fail(f"{failure}\n{_what_the_run_did(model, probe, lab)}\n{describe_page(client, page)}")
            assert turn_state(probe).get("running") is True, "the run had ended before the user pressed start"
            pressed_at = time.monotonic()
            press_start_recording(client, page)
            refused = wait_for_refused_start(client, page, timeout_sec=_REFUSAL_TIMEOUT_SEC)
            seen["refused_after_sec"] = round(time.monotonic() - pressed_at, 1)
            seen["error"] = refused["error"]
            _trace("REFUSED", seen)
            assert turn_state(probe).get("running") is True, "the run had ended before the server answered the start"

            press_stop(client, page)
            wait_until_the_turn_ends(probe, timeout_sec=_TURN_ENDS_TIMEOUT_SEC)
            seen["ended_as"] = last_completion_status(probe)
            _trace("ENDED", seen["ended_as"])

        drive_chat_turn(
            get_e2e_ui_url(),
            probe,
            _ASK,
            invoke_skill=False,
            before_send=agent_bound(agent_id),
            while_open=press_record_on_the_stuck_page,
        )
        _trace("MODEL_CALLS", _model_calls_of_the_agent(model))

    assert "did not accept the recording within" in str(seen["error"]), seen
    assert seen["ended_as"] == "cancelled", seen
