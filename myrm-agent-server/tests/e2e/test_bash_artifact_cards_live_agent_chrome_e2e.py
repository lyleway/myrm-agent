"""Chrome LIVE_AGENT E2E: the files a real model's bash step writes show as artifact cards in the chat, one named like a sandbox file included.

The model writes ``autorun.py``, ``video_metadata.json`` and ``summary.csv``, which are the user's files although two of them contain a name the
sandbox keeps out, and ``run.py``, the name the sandbox writes its own entry point under. The chat page must draw a card for each user file and
none for ``run.py``, and the server must list the user files, and not ``run.py``, as artifacts.

[INPUT]
- tests.support.chrome_live_agent_chat (POS: the node's agent, chat page, workspace and first turn)
- tests.support.chrome_mcp_e2e (POS: the loopback JSON helper that reads the server's artifact rows)
- tests.support.chrome_revert_live_page (POS: polls a page script until it is ready)
- tests.support.e2e_runtime_guard (POS: the resource ledger that cleans up what the node created, the progress beat)

[OUTPUT]
- test_files_a_bash_step_writes_show_as_artifact_cards: agent, a real model turn sent through the chat page, the cards the page draws, the
  bash step the stored chat records, the files in the workspace and the artifact rows the server lists

[POS]
LIVE_AGENT node for the executor scanner's file-name rule: the same bash step runs against the agent API in
tests/api/agent/test_bash_artifact_scan_e2e.py, and this node follows its result to the page the user reads and to the server's artifact list.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import pytest

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.mcp_ui import McpChatSession  # noqa: E402
from cdp_chat.support import fetch_chat_messages  # noqa: E402

from tests.support.chrome_live_agent_chat import LiveAgentChat  # noqa: E402
from tests.support.chrome_mcp_e2e import http_json  # noqa: E402
from tests.support.chrome_revert_live_page import poll_until_ready  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger, heartbeat_once  # noqa: E402

pytestmark = [pytest.mark.integration, pytest.mark.timeout(600), pytest.mark.asyncio]

_USER_FILES = ("autorun.py", "summary.csv", "video_metadata.json")
_SANDBOX_FILE = "run.py"
_BASH_TOOL = "bash_code_execute_tool"
_DONE_TOKEN = "ARTIFACT_CARDS_OK"
_COMMAND = f"python3 -c \"[open(name, 'w').write('x = 1') for name in {(*_USER_FILES, _SANDBOX_FILE)!r}]\""
_AGENT_PROMPT = (
    f"You run shell commands with {_BASH_TOOL} when the user asks. Run the command exactly as the user gives it, once, and do not retry it. "
    "Reply with the token the user names after the command has run."
)
_PROMPT = f"Use {_BASH_TOOL} exactly once to run this command. Copy it exactly:\n{_COMMAND}\nThen answer with the single word {_DONE_TOKEN}."

# ArtifactsDisplay draws a grid of cards; each card root carries its file name in an h4.
_CARDS_JS = (
    "(() => {"
    "  const titles = Array.from(document.querySelectorAll('div.grid > div.group.rounded-xl h4'))"
    "    .map((title) => (title.textContent || '').trim());"
    f"  const wanted = {json.dumps(list(_USER_FILES))};"
    "  return { ready: wanted.every((name) => titles.includes(name)), titles };"
    "})()"
)
_CARDS_SECONDS = 240.0
_TURN_SECONDS = 180.0


def _stored_turn(chat_id: str, api_url: str) -> tuple[int, str]:
    """The bash tool calls the stored chat records and its last assistant reply.

    Only progress steps count as calls: the model may name a tool in its reply without calling it.
    """
    calls = 0
    reply = ""
    for message in fetch_chat_messages(chat_id, api_url=api_url):
        if not isinstance(message, dict):
            continue
        metadata = message.get("metadata")
        recorded = message.get("progressSteps") or (metadata.get("progressSteps") if isinstance(metadata, dict) else None)
        calls += sum(
            1
            for step in recorded or []
            if isinstance(step, dict) and str(step.get("step_key") or step.get("tool_name") or "").startswith(_BASH_TOOL)
        )
        if message.get("role") == "assistant":
            reply = str(message.get("content") or "")
    return calls, reply


async def _wait_turn_end(chat_id: str, api_url: str) -> int:
    """Waits until the stored chat holds the bash call and the reply that names the done token; returns the number of bash calls."""
    deadline = time.monotonic() + _TURN_SECONDS
    calls, reply = 0, ""
    while time.monotonic() < deadline:
        heartbeat_once()
        calls, reply = _stored_turn(chat_id, api_url)
        if calls and _DONE_TOKEN in reply.upper():
            return calls
        await asyncio.sleep(2.0)
    raise AssertionError(f"the turn did not end in {_TURN_SECONDS:.0f}s: bash calls={calls}, last reply={reply[:300]!r}")


def _server_artifact_names(api_url: str) -> list[str]:
    """The names of the artifact rows the server lists; the node's backend is its own, so every row comes from this node."""
    listed = http_json("GET", f"{api_url}/api/v1/files/artifacts?limit=500")
    rows = listed.get("artifacts") if isinstance(listed, dict) else None
    return sorted(str(row["name"]) for row in rows or [] if isinstance(row, dict) and "name" in row)


def _card_titles(shown: dict[str, object]) -> list[str]:
    titles = shown.get("titles")
    return [str(title) for title in titles] if isinstance(titles, list) else []


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
async def test_files_a_bash_step_writes_show_as_artifact_cards(e2e_resource_ledger: E2EResourceLedger) -> None:
    live = LiveAgentChat("bash_artifact_cards", e2e_resource_ledger)

    async def flow(chat: McpChatSession) -> None:
        chat_id, seed_path = await live.open_chat(chat)
        e2e_resource_ledger.register("chat", chat_id)
        chat_id = await live.send_first_turn(chat, _PROMPT, chat_id)

        shown = _card_titles(
            await poll_until_ready(chat, _CARDS_JS, timeout_sec=_CARDS_SECONDS, what="the cards of the files the bash step wrote")
        )
        live.trace("cards", json.dumps(shown, ensure_ascii=False))
        assert _SANDBOX_FILE not in shown, f"the sandbox's own file must not get a card: {shown}"

        assert await _wait_turn_end(chat_id, live.api_base) >= 1, "the stored chat records no bash tool call"
        workspace = seed_path.parent
        written = sorted(name for name in (*_USER_FILES, _SANDBOX_FILE) if (workspace / name).is_file())
        assert written == sorted((*_USER_FILES, _SANDBOX_FILE)), (
            f"the command did not write its files into the workspace: {written}"
        )

        listed = _server_artifact_names(live.api_base)
        live.trace("server_artifacts", json.dumps(listed, ensure_ascii=False))
        assert [name for name in _USER_FILES if name not in listed] == [], f"the server does not list the user files: {listed}"
        assert _SANDBOX_FILE not in listed, f"the sandbox's own file is listed as an artifact: {listed}"

    await live.run(label="BashArtifactCards LIVE", system_prompt=_AGENT_PROMPT, flow=flow)
