"""Chrome E2E: the user presses the page's Stop while the model is still reasoning, before any answer text; the answer settles as stopped.

The user types one message into the composer and presses send. The model streams its reasoning at once and then thinks on for two
minutes. The user presses Stop while the answer holds reasoning and no text. The answer then reads as stopped: its row shows the stop
notice, its run carries one cancelled step and the ``cancelled`` completion status, nothing in it moves any more (no spinner, no
pulsing dot), and it stays that way: the page does not take the stopped run back from the server.

The model is a scripted OpenAI-compatible endpoint: a real model decides by itself whether and for how long it reasons, and this phase
needs the reasoning to be on the page while Stop is pressed. The backend, the agent and the page are the real ones; every action of the
user (type, send, Stop) goes through the page.

Every claim is checked and all violations are reported together; claim A3 (the page attached to the run it had just stopped) names the
stack frames that started each attach request. A page that shows no motion while the run reasons cannot show that a settled run is at
rest, so that case is claim P1.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_stop_while_reasoning_chrome_e2e.py
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from tests.support.chrome_chat_page_observe import turn_state, wait_until_not_streaming, wait_until_the_turn_ends
from tests.support.chrome_chat_page_stop import attach_origins, press_stop_while_reasoning
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_ui_url
from tests.support.chrome_run_settle import motion_claims, read_stopped_run, reattach_claims, stopped_run_claims
from tests.support.chrome_skill_hooks_composer import agent_bound, describe_page, drive_chat_turn
from tests.support.chrome_skill_hooks_live_e2e import BASH_TOOL, SkillChat, new_agent_chat, setup_auto_approving_agent
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.scripted_openai_endpoint import MODEL_ID, ChatRequest, Reply, ScriptedOpenAIEndpoint

_AGENT_TOOLS = ("code_execute",)
_AGENT_SYSTEM_PROMPT = "You answer the user's question."
_ASK = "Think it over before you answer."
_REASONING = "First I work out what is asked. Then I weigh the answer before I write it."
_THINKING_SECONDS = 120.0


def _trace(stage: str, detail: object) -> None:
    print(f"E2E_STOP_REASONING_{stage}: {detail}", flush=True)


def _script(request: ChatRequest) -> Reply:
    """The model of the agent run thinks for two minutes; any other request (title, suggestions) gets a short answer."""
    if BASH_TOOL not in request.tool_names:
        return Reply(text="ok")
    return Reply(text="The answer.", reasoning=_REASONING, hold_seconds=_THINKING_SECONDS)


@dataclass
class _StopWhileReasoning:
    """What the user does once the message is sent: press Stop in the reasoning phase. Each claim that fails is recorded."""

    probe: SkillChat
    claims: list[str] = field(default_factory=list)

    def __call__(self, client: ChromeMcpClient, page: McpPage) -> None:
        try:
            before_press = press_stop_while_reasoning(client, page)
        except AssertionError as failure:
            raise AssertionError(f"{failure}; server turn: {turn_state(self.probe)}; {describe_page(client, page)}") from failure
        pressed_at = time.monotonic()
        self.claims.extend(motion_claims("P1", before_press))
        stopped = read_stopped_run(client, page, pressed_at=pressed_at)
        wait_until_not_streaming(client, page)
        origins = attach_origins(client, page)
        _trace("STOPPED", f"reading={stopped.run}; {stopped.summary}; attach requests started from: {origins}")
        self.claims.extend(stopped_run_claims(stopped))
        self.claims.extend(reattach_claims(origins))
        wait_until_the_turn_ends(self.probe)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="STANDARD", private_reason="global_write_non_namespace"
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_run_stopped_while_the_model_reasons_settles_and_stays_at_rest(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger, monkeypatch: pytest.MonkeyPatch
) -> None:
    endpoint = ScriptedOpenAIEndpoint(_script)
    try:
        # The live provider seeding follows these keys of the process environment: the runtime's default models become the scripted route.
        for prefix in ("BASIC", "LITE"):
            monkeypatch.setenv(f"{prefix}_BASE_URL", endpoint.base_url)
            monkeypatch.setenv(f"{prefix}_MODEL", f"scripted/{MODEL_ID}")
            monkeypatch.setenv(f"{prefix}_API_KEY", "scripted-key")
        agent_id = setup_auto_approving_agent(e2e_resource_ledger, _AGENT_SYSTEM_PROMPT, _AGENT_TOOLS)
        probe = new_agent_chat(tmp_path, e2e_resource_ledger, "reasonstop", agent_id)
        _trace("READY", f"agent={agent_id} chat={probe.chat_id}")
        scenario = _StopWhileReasoning(probe)
        drive_chat_turn(get_e2e_ui_url(), probe, _ASK, invoke_skill=False, before_send=agent_bound(agent_id), while_open=scenario)
        assert not scenario.claims, "\n".join(scenario.claims)
    finally:
        endpoint.close()
