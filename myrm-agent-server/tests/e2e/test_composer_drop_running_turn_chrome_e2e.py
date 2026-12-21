"""Chrome E2E: while a turn runs, a link dropped on the composer is still cited and a file dropped there is refused.

A real agent turn whose model is scripted to think for two minutes, so the composer is dragged onto while the turn is open: a link is
cited like the ``@`` menu's picks are (a running turn does not stop it), and a file is refused the way the drop zone refuses it, by
cancelling the enter and hover and answering ``none`` so the browser opens nothing. The turn is ended with the stop button.

The drags are trusted ``Input.dispatchDragEvent`` events, judged by the page's own audit of them (``tests.support.chrome_drag_drop``).

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_composer_drop_running_turn_chrome_e2e.py
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.support.chrome_chat_page_observe import turn_state, wait_until_the_turn_ends
from tests.support.chrome_chat_page_stop import press_stop
from tests.support.chrome_composer_drop_page import (
    ARTICLE,
    ARTICLE_LABEL,
    LINK_OVERLAY,
    assert_refused,
    assert_taken,
    drag,
    find_spots,
    state_is,
    wait_until,
)
from tests.support.chrome_drag_drop import file_drag, link_drag
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_ui_url
from tests.support.chrome_mcp_e2e.devtools_session import page_devtools_session
from tests.support.chrome_skill_hooks_composer import agent_bound, drive_chat_turn
from tests.support.chrome_skill_hooks_live_e2e import BASH_TOOL, SkillChat, new_agent_chat, setup_auto_approving_agent
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.scripted_openai_endpoint import MODEL_ID, ChatRequest, Reply, ScriptedOpenAIEndpoint

_AGENT_SYSTEM_PROMPT = "You answer the user's question."
_AGENT_TOOLS = ("code_execute",)
_ASK = "Think it over before you answer."
_THINKING_SECONDS = 120.0


def _script(request: ChatRequest) -> Reply:
    """The agent's run thinks for two minutes; any other request (title, suggestions) gets a short answer."""
    if BASH_TOOL not in request.tool_names:
        return Reply(text="ok")
    return Reply(text="The answer.", reasoning="First I work out what is asked.", hold_seconds=_THINKING_SECONDS)


@dataclass(frozen=True)
class _DragsWhileTheTurnRuns:
    """What the user drags onto the composer once the message is sent and the model is still working."""

    probe: SkillChat
    note: Path

    def __call__(self, client: ChromeMcpClient, page: McpPage) -> None:
        wait_until(client, page, state_is("state.loading"), timeout_sec=60.0)
        spots = find_spots(client, page)
        cited = [{"type": "url", "url": ARTICLE, "label": ARTICLE_LABEL}]
        with page_devtools_session(page) as cdp:
            assert_taken(drag(client, page, cdp, link_drag(ARTICLE), spots.box, overlay=LINK_OVERLAY))
            state = wait_until(client, page, state_is("state.references.length === 1"))
            assert state["references"] == cited, state
            assert ARTICLE_LABEL in str(state["chips"]), state

            # A file is not attached while a turn runs: no overlay, and the drag is refused so the browser does not open the file.
            assert_refused(drag(client, page, cdp, file_drag(self.note), spots.box, overlay=None))
            state = wait_until(client, page, state_is("true"))
            files = state["files"]
            assert isinstance(files, list) and self.note.name not in files, state
            assert state["references"] == cited, state
        press_stop(client, page)
        wait_until_the_turn_ends(self.probe)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="STANDARD", private_reason="global_write_non_namespace"
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_while_a_turn_runs_a_dropped_link_is_still_cited_and_a_dropped_file_is_refused(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger, monkeypatch: pytest.MonkeyPatch
) -> None:
    note = tmp_path / "refused-note.txt"
    note.write_text("note\n", encoding="utf-8")
    endpoint = ScriptedOpenAIEndpoint(_script)
    try:
        # The live provider seeding follows these keys of the process environment: the runtime's default models become the scripted route.
        for prefix in ("BASIC", "LITE"):
            monkeypatch.setenv(f"{prefix}_BASE_URL", endpoint.base_url)
            monkeypatch.setenv(f"{prefix}_MODEL", f"scripted/{MODEL_ID}")
            monkeypatch.setenv(f"{prefix}_API_KEY", "scripted-key")
        agent_id = setup_auto_approving_agent(e2e_resource_ledger, _AGENT_SYSTEM_PROMPT, _AGENT_TOOLS)
        probe = new_agent_chat(tmp_path, e2e_resource_ledger, "linkdrop", agent_id)
        scenario = _DragsWhileTheTurnRuns(probe, note)
        drive_chat_turn(get_e2e_ui_url(), probe, _ASK, invoke_skill=False, before_send=agent_bound(agent_id), while_open=scenario)
        assert turn_state(probe).get("running") is False, turn_state(probe)
    finally:
        endpoint.close()
