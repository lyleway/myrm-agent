"""@input: tests.api.agent.scripted_model (turn streaming), tests.support.scripted_openai_endpoint (scripted model), tests.api.agent.ptc_gates.mcp_server (the server whose call log is read)
@output: Mode, MODES, SECURITY_CONFIGS, Decision, ToolCall, run_script, call_tool, script_for, BooksServer, Card, Turn, GateRun, StartGate
@pos: [T] Drives one scripted tool call through the real agent API, answers the approval cards it raises, and reads what the server behind the call received, so a gate test asserts on what got through and not on what a message says.
"""

from __future__ import annotations

import json
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from fastapi.testclient import TestClient

from tests.api.agent.ptc_gates.mcp_server import SERVER_NAME
from tests.api.agent.scripted_model import stream_agent_turn
from tests.support.scripted_openai_endpoint import ChatRequest, Reply, Script, ScriptedOpenAIEndpoint

Mode = Literal["yolo", "ask"]
Decision = Literal["approve", "reject"]

MODES: tuple[Mode, ...] = ("yolo", "ask")
# YOLO with auto review asks a person only where a gate insists on one; ask mode asks about every call that is not read-only.
SECURITY_CONFIGS: dict[Mode, dict[str, bool]] = {
    "yolo": {"yoloModeEnabled": True, "autoModeEnabled": True},
    "ask": {"yoloModeEnabled": False, "autoModeEnabled": False},
}

_BASH_TOOL = "bash_code_execute_tool"
_APPROVAL_EVENT = "tool_approval_request"
_USER_WORDS = "make the call of the gate test"
_SERVER_FILE = Path(__file__).resolve().with_name("mcp_server.py")


@dataclass(frozen=True)
class ToolCall:
    """The one tool call the scripted model makes each time the user speaks."""

    tool: str
    args: dict[str, object]

    @property
    def is_script(self) -> bool:
        return self.tool == _BASH_TOOL


def run_script(source: str) -> ToolCall:
    """The model runs a Python script with the bash tool; the server's tools reach it as functions of a skill module."""
    return ToolCall(_BASH_TOOL, {"command": source, "reason": "run the script the user asked for"})


def call_tool(function: str, **arguments: object) -> ToolCall:
    """The model calls a tool of the server directly, the way the agent offers a server small enough to bind."""
    return ToolCall(f"mcp__{SERVER_NAME}__{function}_tool", arguments)


def _text_of(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return ""


def _answered_since_the_user_spoke(request: ChatRequest) -> bool:
    """Whether a tool has answered since the user last said ``_USER_WORDS``.

    The agent also speaks to the model as the user (a reminder of the citation rules after a tool's answer), so the
    role of the newest message does not tell the user's turn from the agent's own note: only the user's words do.
    """
    for message in reversed(request.messages):
        role = message.get("role")
        if role == "tool":
            return True
        if role == "user" and _USER_WORDS in _text_of(message.get("content")):
            return False
    return False


def script_for(call: ToolCall) -> Script:
    """A model that makes ``call`` whenever the user speaks and ends the turn once the call has been answered."""

    def script(request: ChatRequest) -> Reply:
        if _answered_since_the_user_spoke(request):
            return Reply(text="done")
        # The chat's own helper calls (a title, an analysis) offer no tools: they get a plain answer.
        if call.tool in request.tool_names:
            return Reply(tool_name=call.tool, tool_args=call.args)
        return Reply(text="ok")

    return script


@dataclass(frozen=True)
class BooksServer:
    """The stdio MCP server the agent is given, and the log of the calls that reached it."""

    log: Path

    @property
    def mcp_cfg(self) -> list[dict[str, object]]:
        return [
            {
                "name": SERVER_NAME,
                "type": "stdio",
                "command": sys.executable,
                "args": [str(_SERVER_FILE), str(self.log)],
                "connect_timeout": 60,
                "description": "notes and invoices",
            }
        ]

    def calls(self) -> list[dict[str, object]]:
        """What reached the server, oldest first."""
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line]


def _entry(value: object) -> dict[str, object]:
    """The first entry of a list of mappings; empty when the value is not one."""
    if isinstance(value, list) and value and isinstance(value[0], dict):
        return value[0]
    return {}


@dataclass(frozen=True)
class Card:
    """An approval pause the agent raised for a person."""

    data: dict[str, object]

    @property
    def action(self) -> dict[str, object]:
        """What the card asks about: the tool or script, with the reason it needs a person."""
        return _entry(self.data.get("actionRequests"))

    @property
    def review(self) -> dict[str, object]:
        """How the card may be answered, and what marks it as a payment."""
        return _entry(self.data.get("reviewConfigs"))

    @property
    def digest(self) -> str | None:
        """The fingerprint of the exact action, which a person's approval of a payment has to echo."""
        digest = self.review.get("actionDigest")
        return digest if isinstance(digest, str) and digest else None


@dataclass(frozen=True)
class Turn:
    """One request of a run: the cards it paused on and what the tools answered the model during it."""

    cards: list[Card]
    tool_texts: list[str]

    @property
    def card(self) -> Card:
        assert len(self.cards) == 1, f"expected one approval card, got {len(self.cards)}: {self.cards}"
        return self.cards[0]

    def said(self, fragment: str) -> bool:
        """Whether a tool told the model ``fragment``: the refusal of a gate names itself."""
        return any(fragment in text for text in self.tool_texts)


def _tool_texts(requests: list[ChatRequest]) -> list[str]:
    """What the tools answered the model, oldest first, each text once: every request repeats the conversation so far."""
    texts: dict[str, None] = {}
    for request in requests:
        for message in request.messages:
            if message.get("role") == "tool":
                content = message.get("content")
                texts[content if isinstance(content, str) else json.dumps(content)] = None
    return list(texts)


class GateRun:
    """A chat with the scripted model, the way a person uses it: speak, and answer the card the agent pauses on."""

    def __init__(self, client: TestClient, endpoint: ScriptedOpenAIEndpoint, books: BooksServer) -> None:
        self._client = client
        self._endpoint = endpoint
        self._books = books
        self._chat_id = f"ptc-gate-{uuid.uuid4().hex[:8]}"
        self._waiting: Card | None = None

    def ask(self) -> Turn:
        """The user speaks; the model makes its tool call."""
        return self._stream(query=_USER_WORDS)

    def decide(self, decision: Decision, *, echo_digest: bool = True, remember: bool = False) -> Turn:
        """Answer the card the last turn paused on, as the app does: an approval of a payment echoes the card's digest."""
        card = self._waiting
        assert card is not None, "no approval card is waiting for an answer"
        answer: dict[str, object] = {"type": decision}
        if decision == "approve" and echo_digest and card.digest:
            answer["actionDigest"] = card.digest
        if remember:
            answer["extensions"] = {"allowAlways": True}
        return self._stream(resume_value={"decisions": [answer]})

    def _stream(self, *, query: str = "", resume_value: dict[str, object] | None = None) -> Turn:
        seen = len(self._endpoint.requests)
        result = stream_agent_turn(
            self._client, self._chat_id, query=query, resume_value=resume_value, mcp_cfg=self._books.mcp_cfg
        )
        assert result.status == 200, result.status
        # A failure of the run itself would leave every "nothing got through" assertion true for the wrong reason.
        assert result.of_type("error") == [], result.of_type("error")
        cards = [Card(data) for event in result.of_type(_APPROVAL_EVENT) if isinstance(data := event.get("data"), dict)]
        self._waiting = cards[-1] if cards else None
        return Turn(cards, _tool_texts(self._endpoint.requests[seen:]))


class StartGate(Protocol):
    """What the ``start_gate`` fixture hands a test."""

    def __call__(self, mode: Mode, call: ToolCall, *, network: bool = True) -> GateRun: ...
