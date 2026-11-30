"""The chain the cache-marker request tests walk: the pipeline's breakpoints, the model call, the request body.

[INPUT]
- agent.context_management ExplicitCacheProcessor (POS: the producer of the breakpoints, run for real)
- agent.context_management.infra.cache_metrics_collector (POS: the processor's per-call snapshot, reset after a run)
- core.llm::create_chat_model (POS: the production model factory the request is built through)
- golden_recorder::Record (POS: one recorded request)

[OUTPUT]
- marked_by_pipeline: the messages as the context pipeline hands them to the model (marked copies, input untouched)
- marks_in: every value stored under a key (default ``cache_control``) anywhere in a request body
- tool_call / sent_request: a tool call, and the one request a conversation makes for a model
- request_blocks: the content blocks of a Messages request, system first
- Anchor / anthropic_anchors / expected_anchors: where a Messages request carries its breakpoints, and where the
  marked messages say they must be
- nested_marks: ``cache_control`` inside a ``tool_result``'s own content blocks (the API refuses it there)

[POS]
The producer (processor), the transport and each API's reading of a breakpoint are tested apart; these helpers connect
them so a test can say "what the pipeline marked is what the provider is sent", with an oracle written from the messages
alone, not from the wire code under test.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from langchain_core.messages import AIMessage, BaseMessage, ToolCall, ToolMessage

from myrm_agent_harness.agent.context_management.infra.cache_metrics_collector import (
    clear_pending_explicit_cache_snapshot,
)
from myrm_agent_harness.agent.context_management.pipeline.base import ProcessorContext
from myrm_agent_harness.agent.context_management.pipeline.processors.cache_optimizer import ExplicitCacheProcessor
from myrm_agent_harness.toolkits.llms.core.llm import create_chat_model

from .golden_recorder import Record

Anchor = tuple[str, str]
# The block types the Messages API accepts a breakpoint on.
CARRIERS = frozenset({"text", "image", "document", "tool_use", "tool_result"})


async def marked_by_pipeline(messages: Sequence[BaseMessage], model_name: str) -> list[BaseMessage]:
    """What the pipeline's explicit-cache step makes of ``messages`` for ``model_name``; unchanged when it skips them.

    The breakpoint spacing is tight so that a short test conversation gets several of them, as a long real one does.
    """
    processor = ExplicitCacheProcessor(safe_block_interval=3, min_message_gap=1, max_breakpoints=4)
    context = ProcessorContext(messages=list(messages), user_query="q", chat_id="chat", user_id="user")
    context.metadata.update(model_name=model_name, turn_count=2, compression_count=0)
    if not await processor.should_process(context):
        return list(messages)
    try:
        return (await processor.process(context)).messages
    finally:
        clear_pending_explicit_cache_snapshot()


def marks_in(node: object, key: str = "cache_control") -> list[object]:
    """Every value stored under ``key`` anywhere in a request body."""
    found: list[object] = []
    if isinstance(node, Mapping):
        for name, value in node.items():
            found.extend([value] if name == key else marks_in(value, key))
    elif isinstance(node, list):
        for item in node:
            found.extend(marks_in(item, key))
    return found


def tool_call(call_id: str) -> ToolCall:
    return ToolCall(name="read_file", args={"path": "a"}, id=call_id, type="tool_call")


async def sent_request(sink: list[Record], model: str, messages: Sequence[BaseMessage], **kwargs: object) -> Record:
    """The one request ``messages`` make for ``model``, recorded where the call reaches the network layer."""
    sink.clear()
    llm = create_chat_model(model, streaming=False, api_key="sk-offline", max_tokens=128, **kwargs)
    await llm.ainvoke(list(messages))
    assert len(sink) == 1, f"{model} sent {len(sink)} requests"
    return sink[0]


def _identity(block: Mapping[str, object]) -> str:
    for key in ("text", "id", "tool_use_id"):
        value = block.get(key)
        if isinstance(value, str):
            return value.strip()
    return ""


def request_blocks(body: Mapping[str, object]) -> list[Mapping[str, object]]:
    """The content blocks of a Messages request: the system blocks, then those of each turn."""
    system = body.get("system")
    turns = body.get("messages")
    blocks: list[Mapping[str, object]] = list(system) if isinstance(system, list) else []
    for turn in turns if isinstance(turns, list) else []:
        blocks.extend(turn["content"])
    return blocks


def anthropic_anchors(body: Mapping[str, object]) -> list[Anchor]:
    """(block type, identity) of every block of a Messages request that carries a breakpoint, in request order."""
    return [(str(block["type"]), _identity(block)) for block in request_blocks(body) if "cache_control" in block]


def nested_marks(body: Mapping[str, object]) -> int:
    """Breakpoints written inside a ``tool_result``'s content blocks instead of on the ``tool_result`` itself."""
    count = 0
    for block in request_blocks(body):
        inner = block.get("content")
        if block["type"] == "tool_result" and isinstance(inner, list):
            count += sum(isinstance(part, Mapping) and "cache_control" in part for part in inner)
    return count


def _anchor_of(message: BaseMessage) -> Anchor | None:
    if isinstance(message, ToolMessage):
        return "tool_result", message.tool_call_id
    if isinstance(message, AIMessage) and message.tool_calls:
        return "tool_use", str(message.tool_calls[-1]["id"])
    content = message.content
    texts = (
        [content]
        if isinstance(content, str)
        else [part["text"] for part in content if isinstance(part, dict) and part.get("type") == "text"]
    )
    visible = [text.strip() for text in texts if text.strip()]
    return ("text", visible[-1]) if visible else None


def expected_anchors(messages: Sequence[BaseMessage]) -> list[Anchor]:
    """Where the Messages API must see the breakpoints of the marked ``messages``, in request order.

    A breakpoint closes its message: on the last tool call of an assistant message that has any, on the tool result
    itself, else on the last non-blank text. A message with nothing to carry one carries none.
    """
    anchors = (_anchor_of(m) for m in messages if "cache_control" in m.additional_kwargs)
    return [anchor for anchor in anchors if anchor is not None]
