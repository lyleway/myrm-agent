"""A scripted model that makes one tool call per user message, then answers from what the tool returned.

[INPUT]
- tests.support.scripted_openai_endpoint (POS: the localhost OpenAI-compatible endpoint a test scripts)

[OUTPUT]
- ScriptedToolCallModel: that model behind a localhost endpoint, and the model every LIVE seeding of that process picks while it
  is open; ``requests`` is every request it was given; ``think_for`` keeps the turn running for that long after the tool answered

[POS]
The approval-card nodes whose subject is the card and what the tool receives, not what a model writes: a live model refuses a path
outside the workspace on its own and drops or rewrites the invisible characters it is asked to copy, so the call is scripted while
the browser, the server, the agent and the tool stay real. A node that needs the run still in flight after the tool has answered
(a browser session is open only while a run holds it) has the model think before it answers.
"""

from __future__ import annotations

from collections.abc import Callable
from types import TracebackType

import pytest

from tests.support.scripted_openai_endpoint import ChatRequest, Reply, ScriptedOpenAIEndpoint

_MODEL = "openai-like/scripted-model"
_API_KEY = "scripted-key"  # the endpoint takes any key
_REASONING = "The tool has answered. I weigh what it returned before I write the answer."


def _tool_text_of_this_turn(request: ChatRequest) -> str | None:
    """What the tool returned in the turn that is running; None while no tool has answered in it yet.

    The turn starts after the assistant's last answer, not at the newest user message: the agent can add a note of its own
    after a tool's result, and that note is not the user speaking.
    """
    for message in reversed(request.messages):
        role = message.get("role")
        if role == "assistant" and not message.get("tool_calls"):
            return None
        if role == "tool":
            content = message.get("content")
            return content if isinstance(content, str) else str(content)
    return None


class ScriptedToolCallModel:
    """Calls ``tool`` once for each user message, then says ``answer(tool result)``.

    ``with ScriptedToolCallModel(tool, args, answer) as model:`` opens it. ``args`` is the call's arguments, or a function from
    the user's message to them for a chat whose turns read different things. While the model is open the process environment
    names its endpoint as the BASIC and LITE model, so the provider seeding of every LIVE node in the process picks it (and
    probes it, which costs nothing) instead of the shared gateway.

    ``think_for`` is how many seconds the model thinks, with its reasoning already streaming, between the tool's answer and its
    own: the turn stays in flight for that long, with the browser session the tool used still open. Closing the model ends it.
    """

    def __init__(
        self,
        tool_name: str,
        tool_args: dict[str, object] | Callable[[str], dict[str, object]],
        answer: Callable[[str], str],
        *,
        think_for: float = 0.0,
    ) -> None:
        self._tool_name = tool_name
        self._tool_args = tool_args
        self._answer = answer
        self._think_for = think_for
        self._endpoint = ScriptedOpenAIEndpoint(self._reply)
        self._environment = pytest.MonkeyPatch()

    def __enter__(self) -> ScriptedToolCallModel:
        for tier in ("BASIC", "LITE"):
            self._environment.setenv(f"{tier}_MODEL", _MODEL)
            self._environment.setenv(f"{tier}_BASE_URL", self.base_url)
            self._environment.setenv(f"{tier}_API_KEY", _API_KEY)
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None) -> None:
        self._environment.undo()
        self._endpoint.close()

    @property
    def base_url(self) -> str:
        return self._endpoint.base_url

    @property
    def requests(self) -> list[ChatRequest]:
        """Every request the model was given, the agent's own calls and the chat's helper calls alike."""
        return self._endpoint.requests

    def _reply(self, request: ChatRequest) -> Reply:
        if self._tool_name not in request.tool_names:
            return Reply(text="ok")  # the chat's helper calls (its title, say) carry no tools
        tool_text = _tool_text_of_this_turn(request)
        if tool_text is not None:
            return Reply(
                text=self._answer(tool_text),
                reasoning=_REASONING if self._think_for else "",
                hold_seconds=self._think_for,
            )
        args = self._tool_args(request.last_user_text) if callable(self._tool_args) else self._tool_args
        return Reply(tool_name=self._tool_name, tool_args=args)
