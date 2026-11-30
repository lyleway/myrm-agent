"""The identity of a memoised model call.

[INPUT]
- __future__
- hashlib::sha256
- json::dumps
- dataclasses::dataclass

[OUTPUT]
- MemoKey: the identity of one model call inside one turn
- compute_memo_key: build a MemoKey from the call's inputs
- context_fingerprint: fingerprint of the request's messages (prompt-cache markers excluded) and output-affecting parameters

[POS]
Framework-level key computation for the model-call memo ledger. A key names one model call
so that a later call with the same identity can read the recorded answer instead of paying
for the model again. The key has three parts that must never be conflated:

* **Who** — the session and the turn. The turn identity must be stable across a crash and
  the resume of that same turn, and must differ between two different turns; a caller
  supplies it (see `call_scope`), because only the caller knows which turn this is.
* **Which call** — the ordinal of the call inside that turn.
* **What was asked** — the model identity and a fingerprint of the request. The model
  identity is part of the key because a failover swaps the model mid-turn: without it, the
  answer produced by the first model would be handed back as the second model's answer.
  Prompt-cache markers are not part of what was asked: they steer the provider's cache, never
  the answer, and a replay may place them differently (another cache tier, an endpoint that
  refuses them), so they must not split the key.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

# Parameters that change what the model answers. Anything outside this list (logging
# switches, tracing ids, callbacks) cannot change the answer and must not split the key.
OUTPUT_AFFECTING_PARAMS = (
    "temperature",
    "top_p",
    "max_tokens",
    "seed",
    "n",
    "stop",
    "tool_choice",
    "response_format",
)

_CACHE_MARKER = "cache_control"

_SEP = "\x1f"


@dataclass(frozen=True)
class MemoKey:
    """The identity of one model call."""

    session_id: str
    turn_id: str
    ordinal: int
    model: str
    context_fingerprint: str

    @property
    def digest(self) -> str:
        """The storage key: a stable digest of every part."""
        raw = _SEP.join(
            (
                self.session_id,
                self.turn_id,
                str(self.ordinal),
                self.model,
                self.context_fingerprint,
            )
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _unmarked_part(part: object) -> object:
    if isinstance(part, Mapping) and _CACHE_MARKER in part:
        return {key: value for key, value in part.items() if key != _CACHE_MARKER}
    return part


def _without_cache_markers(message: Mapping[str, object]) -> Mapping[str, object]:
    """``message`` without the prompt-cache marker it carries or its content parts carry.

    An unmarked message is returned as it is: a long conversation is not copied on every call. A marked one is
    copied, because the caller keeps its markers.
    """
    content = message.get("content")
    parts = content if isinstance(content, list) else []
    parts_marked = any(isinstance(part, Mapping) and _CACHE_MARKER in part for part in parts)
    if _CACHE_MARKER not in message and not parts_marked:
        return message
    unmarked = {key: value for key, value in message.items() if key != _CACHE_MARKER}
    if parts_marked:
        unmarked["content"] = [_unmarked_part(part) for part in parts]
    return unmarked


def context_fingerprint(
    message_dicts: list[dict[str, Any]],
    params: dict[str, Any] | None = None,
) -> str:
    """Fingerprint the request's messages (cache markers aside) and the parameters that shape the answer."""
    shaped = {name: (params or {}).get(name) for name in OUTPUT_AFFECTING_PARAMS if name in (params or {})}
    payload = {"messages": [_without_cache_markers(message) for message in message_dicts], "params": shaped}
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def compute_memo_key(
    *,
    session_id: str,
    turn_id: str,
    ordinal: int,
    model: str,
    message_dicts: list[dict[str, Any]],
    params: dict[str, Any] | None = None,
) -> MemoKey:
    """Build the identity of one model call."""
    return MemoKey(
        session_id=session_id,
        turn_id=turn_id,
        ordinal=ordinal,
        model=model,
        context_fingerprint=context_fingerprint(message_dicts, params),
    )
