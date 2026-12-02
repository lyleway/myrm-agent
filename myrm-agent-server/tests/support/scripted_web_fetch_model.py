"""A scripted model for the web_fetch chat nodes: it reads the pages a node names, then cites what came back.

[INPUT]
- tests.support.scripted_openai_endpoint (POS: the localhost OpenAI-compatible endpoint a test scripts)
- tests.support.test_secrets::effective_test_secrets (POS: a non-empty process-environment value wins over ``.env.test``)

[OUTPUT]
- FetchPlan: the pages one node's model reads, the pages it reads again when none came back, the words of its answer,
  and the follow-up it answers from history
- ScriptedWebFetchModel: that model behind a localhost endpoint, and the model every LIVE seeding of that process picks
  while it is open; ``tool_texts`` and ``tool_texts_before`` are what the tool returned to it and ``requests`` is every
  request it was given (the tools offered, the user message): the model-facing contract the UI nodes assert beside what
  the page shows
- WEB_FETCH_TOOL: the name of the tool the plan's calls use and the nodes assert on

[POS]
The UI nodes of the web_fetch chat E2E test the card, the citation chips and the full-output drawer, which do not depend
on who writes the reply. A scripted model makes those nodes deterministic and keeps them off the shared model quota; the
live model of the one-turn node covers how a real model drives the tool.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from types import TracebackType

import pytest

from tests.support.scripted_openai_endpoint import ChatRequest, Reply, ScriptedOpenAIEndpoint

WEB_FETCH_TOOL = "web_fetch_tool"
_MARKER = re.compile(r"【(\d+)】")
_MODEL = "openai-like/scripted-model"
_API_KEY = "scripted-key"  # the endpoint takes any key


@dataclass(frozen=True)
class FetchPlan:
    """What one node's model does: read ``urls`` in one call, answer with ``answer`` plus the markers of the pages it got."""

    urls: tuple[str, ...]
    answer: str
    # What a model does when its one read delivered no page (a denied or failed call): read these in a second call.
    retry_urls: tuple[str, ...] = ()
    # (words of a later question, the answer to give to it from the conversation alone)
    follow_up: tuple[str, str] | None = None


def _text(content: object) -> str:
    return content if isinstance(content, str) else str(content)


def _tool_texts(request: ChatRequest) -> list[str]:
    return [_text(message.get("content")) for message in request.messages if message.get("role") == "tool"]


class ScriptedWebFetchModel:
    """The model of one node, behind a localhost endpoint: ``with ScriptedWebFetchModel(plan) as model:``.

    While it is open the process environment names this endpoint as the BASIC and LITE model, so the provider seeding of
    every LIVE node in the process picks it (and probes it, which costs nothing) instead of the shared gateway.
    """

    def __init__(self, plan: FetchPlan) -> None:
        self._plan = plan
        self._endpoint = ScriptedOpenAIEndpoint(self._reply)
        self._environment = pytest.MonkeyPatch()

    def __enter__(self) -> ScriptedWebFetchModel:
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

    @property
    def tool_texts(self) -> list[str]:
        """What the tool returned to the model, as the conversation carried it when the model was last given any."""
        return next((texts for request in reversed(self._endpoint.requests) if (texts := _tool_texts(request))), [])

    def tool_texts_before(self, question: str) -> list[str]:
        """What the model's newest call for ``question`` carried of earlier tool results.

        The chat's helper calls after a turn (its implicit-context analysis, say) quote the question as well but offer no
        tools: they are not the model's call for it.
        """
        asked = [
            request
            for request in self._endpoint.requests
            if WEB_FETCH_TOOL in request.tool_names and question in request.last_user_text
        ]
        return _tool_texts(asked[-1]) if asked else []

    def _reply(self, request: ChatRequest) -> Reply:
        if WEB_FETCH_TOOL not in request.tool_names:
            return Reply(text="ok")  # the chat's helper calls (its title, say) carry no tools
        if self._plan.follow_up and self._plan.follow_up[0] in request.last_user_text:
            return Reply(text=self._plan.follow_up[1])
        returned = _tool_texts(request)
        if not returned:
            return self._read(self._plan.urls)
        if self._plan.retry_urls and len(returned) == 1 and not _MARKER.search(returned[0]):
            return self._read(self._plan.retry_urls)
        numbers = sorted({int(number) for text in returned for number in _MARKER.findall(text)})
        return Reply(text=" ".join([self._plan.answer, *(f"【{number}】" for number in numbers)]))

    @staticmethod
    def _read(urls: tuple[str, ...]) -> Reply:
        return Reply(tool_name=WEB_FETCH_TOOL, tool_args={"urls": list(urls), "reason": "Read the pages you named."})
