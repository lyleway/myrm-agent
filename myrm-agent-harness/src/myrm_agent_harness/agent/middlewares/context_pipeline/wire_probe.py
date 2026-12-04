"""Wire probe: one calibration sample per turn, the local token estimate next to the provider's count.

[INPUT]
- agent.middlewares.context_pipeline.context_pipeline_helpers::RequestTokens, extract_tool_names_and_schemas (POS: the local estimate of a request and the stable schema text of its bound tools)
- utils.token_estimation::estimate_messages_tokens (POS: the local estimator every context decision runs on)
- utils.token_economics.tracker::get_token_tracker, record_turn_context (POS: request-scoped usage tracker and the turn facts it exports)

[OUTPUT]
- WireProbe: measures the request of a turn's first model call and pairs it with the usage the provider reports for it
- open_wire_probe(): the probe of this call, or None when the turn already has its sample

[POS]
The measurement source for every threshold that is a multiple of the local token estimate (schema budgets, the
hysteresis margin, the proactive reset). It writes sizes, the configured model id and a digest, never text: the facts
it exports are integers, a model identifier and a 16-hex-digit hash, so a persisted turn cannot leak what the model
was sent.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence

from langchain.agents.middleware import ModelRequest
from langchain_core.messages import AIMessage, BaseMessage

from myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_helpers import (
    RequestTokens,
    extract_tool_names_and_schemas,
)
from myrm_agent_harness.utils.token_economics.tracker import TokenTracker, get_token_tracker, record_turn_context
from myrm_agent_harness.utils.token_estimation import estimate_messages_tokens

_SAMPLED_KEY = "wire_hash"
_DIGEST_HEX_CHARS = 16
_MODEL_ID_MAX_CHARS = 80


def _message_text(msg: BaseMessage) -> str:
    """The text a message carries: text parts and the arguments of its tool calls (images are counted by tokens only)."""
    content = msg.content
    if isinstance(content, str):
        text = content
    else:
        text = "".join(
            part if isinstance(part, str) else str(part.get("text", ""))
            for part in content
            if isinstance(part, str) or (isinstance(part, dict) and part.get("type") == "text")
        )
    if isinstance(msg, AIMessage) and msg.tool_calls:
        text += "".join(f"{call.get('name', '')}{call.get('args', '')}" for call in msg.tool_calls)
    return text


def _measure(messages: Sequence[BaseMessage], tools: Sequence[tuple[str, str]]) -> tuple[int, str]:
    """Characters and digest of everything the request carries in text."""
    digest = hashlib.sha256()
    chars = 0
    for name, schema in tools:
        digest.update(name.encode())
        digest.update(schema.encode())
        chars += len(name) + len(schema)
    for msg in messages:
        text = _message_text(msg)
        digest.update(msg.type.encode())
        digest.update(text.encode())
        chars += len(text)
    return chars, digest.hexdigest()[:_DIGEST_HEX_CHARS]


def _model_id(request: ModelRequest) -> str:
    """The identifier the request's model is configured with, or empty when it has none."""
    for attribute in ("model_name", "model"):
        value = getattr(request.model, attribute, None)
        if isinstance(value, str) and value:
            return value[:_MODEL_ID_MAX_CHARS]
    return ""


class WireProbe:
    """The request of one model call, measured before the call and completed with the provider's usage after it."""

    __slots__ = ("_calls_before", "_chars", "_digest", "_model", "_msgs_tokens", "_tools_tokens", "_tracker")

    def __init__(
        self, tracker: TokenTracker, *, chars: int, digest: str, msgs_tokens: int, tools_tokens: int, model: str
    ) -> None:
        self._tracker = tracker
        self._calls_before = tracker.call_count
        self._chars = chars
        self._digest = digest
        self._msgs_tokens = msgs_tokens
        self._tools_tokens = tools_tokens
        self._model = model

    def close(self) -> None:
        """Record the sample when exactly one call was recorded since the probe opened and it carried a prompt count.

        A call that failed, a provider that reports no usage, or a wrapper that issued several calls for the one
        request leave the turn without a sample: pairing the estimate with the wrong count would poison the ratio.
        """
        last_call = self._tracker.usage.last_call
        if self._tracker.call_count != self._calls_before + 1 or last_call is None or last_call.prompt_tokens <= 0:
            return
        record_turn_context(
            {
                "wire_chars": self._chars,
                "wire_msgs_tokens": self._msgs_tokens,
                "wire_tools_tokens": self._tools_tokens,
                "wire_prompt_tokens": last_call.prompt_tokens,
                "wire_model": self._model,
                _SAMPLED_KEY: self._digest,
            }
        )


def open_wire_probe(request: ModelRequest, tokens: RequestTokens, *, messages_unchanged: bool) -> WireProbe | None:
    """Probe the request of the turn's first model call, or None once the turn has its sample.

    ``tokens`` is the local estimate of the request as it entered the pipeline: it describes ``request.messages`` only
    when the pipeline left them unchanged (``messages_unchanged``); a compacted request is estimated again here.
    """
    tracker = get_token_tracker()
    if tracker is None or _SAMPLED_KEY in tracker.turn_context:
        return None
    messages: list[BaseMessage] = list(request.messages)
    chars, digest = _measure(messages, extract_tool_names_and_schemas(request) or ())
    return WireProbe(
        tracker,
        chars=chars,
        digest=digest,
        msgs_tokens=tokens.messages if messages_unchanged else estimate_messages_tokens(messages),
        tools_tokens=tokens.tools,
        model=_model_id(request),
    )
