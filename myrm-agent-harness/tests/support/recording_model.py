"""A scripted chat model that records the tools every call binds it to and the prompt it is sent.

[INPUT]
- langchain_core.language_models::FakeListChatModel (POS: the scripted model whose answers are replayed in order)

[OUTPUT]
- RecordingModel: answers from a script and records, per model call, the sorted names of the tools it was bound with
  (``bound_tool_names``), the prompt it was sent (``prompts``) and the distinct tool sets in the order the model saw
  them (``offered()``)

[POS]
Pytest-only helper for tests that run a real agent and read what the model is offered, which is the compiled graph's
tool array and not the agent's tool list: the array decides the provider cache of the whole prefix, so a test of a tool
that comes or goes asserts it here.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun
from langchain_core.language_models import FakeListChatModel
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatGenerationChunk
from pydantic import Field


class RecordingModel(FakeListChatModel):
    """Scripted model that records the tools each call is bound with and the prompt each call is sent."""

    bound_tool_names: list[tuple[str, ...]] = Field(default_factory=list)
    prompts: list[str] = Field(default_factory=list)

    def bind_tools(self, tools: Sequence[object], **kwargs: object) -> RecordingModel:
        self.bound_tool_names.append(tuple(sorted(str(getattr(tool, "name", "")) for tool in tools)))
        return self

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: object,
    ) -> AsyncIterator[ChatGenerationChunk]:
        self.prompts.append("\n".join(str(message.content) for message in messages))
        async for chunk in super()._astream(messages, stop, run_manager, **kwargs):
            yield chunk

    def offered(self) -> list[tuple[str, ...]]:
        """The distinct tool sets the model was bound with, in the order it saw them."""
        return list(dict.fromkeys(self.bound_tool_names))
