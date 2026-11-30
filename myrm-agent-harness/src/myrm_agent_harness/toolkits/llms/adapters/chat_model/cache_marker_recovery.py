"""Prompt-cache markers an endpoint refuses: strip them, retry once, and send none there again.

[INPUT]
- errors.normalize::normalize_provider_error (POS: HTTP status and lower-cased error text of a rejection)
- toolkits.llms.capability_learner::get_capability_learner (POS: in-process capability memory that expires)
- toolkits.llms.allowed_tools_capability::normalize_model_capability_key (POS: stable model + endpoint key)

[OUTPUT]
- is_cache_marker_rejection(): whether an error is an endpoint refusing a ``cache_control`` / ``cachePoint`` marker
- strip_cache_markers(): remove every message-level and part-level marker from message dicts, in place
- recover_cache_markers(): strip a refused request's markers and remember the endpoint; True when the caller should retry
- drop_refused_cache_markers(): strip the markers an endpoint already refused, before a request is sent
- TransportChatModelCacheMarkerMixin: the two calls above bound to the model and endpoint of the chat model

[POS]
Shared by the sync/async generation and streaming loops of TransportChatModel. The context pipeline marks the
messages of every Claude route, and a gateway or model that does not implement prompt caching answers each such
request with a 400 naming the marker. Only the markers change between attempts: the conversation, the tools and the
parameters stay byte-identical. A refusal that does not name the field, or names it for a content fault (an empty text
block), is not decided here and the original error propagates. The memory is per process and expires, so an endpoint
that adds prompt caching later is asked again.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping, MutableSequence
from typing import TYPE_CHECKING, Final

from myrm_agent_harness.toolkits.llms.allowed_tools_capability import normalize_model_capability_key
from myrm_agent_harness.toolkits.llms.capability_learner import get_capability_learner
from myrm_agent_harness.toolkits.llms.errors.normalize import normalize_provider_error

logger = logging.getLogger(__name__)

CAPABILITY_REJECTS_CACHE_CONTROL: Final = "rejects_cache_control"
# An hour: long enough that an endpoint without prompt caching is not asked on every request, short enough that one
# that adds it is found again.
_REFUSAL_MEMORY_SECONDS: Final = 3600

# The text is lower-cased by ``normalize_provider_error``; the flag keeps a raw message matching as well.
_FLAGS: Final = re.IGNORECASE
# Where the refusal is aimed: Anthropic's field, or Bedrock's block.
_MARKER_FIELD: Final = re.compile(r"\bcache_control\b|\bcachepoint\b", _FLAGS)
# A refusal that names the field and says it is not accepted. Bare ``invalid`` is left out on purpose: it prefixes
# nearly every 400 (``invalid_request_error``) and says nothing about this field.
_REFUSAL: Final = re.compile(
    r"\bunexpected\b|\bunrecognized\b|\bnot permitted\b|\bnot allowed\b|\bnot recognized\b|\bunsupported\b"
    r"|\binvalid[_ ]field\b|\bextra (?:inputs?|fields?)\b|\bnot support(?:ed)?\b|n['\u2019]t support(?:ed)?\b",
    _FLAGS,
)
# A strict decoder that refuses the field as an unknown member (``unknown field``, ``invalid parameter``): the
# adjective counts only beside a schema-member noun.
_MEMBER_REFUSAL: Final = re.compile(
    r"\b(?:un(?:known|permitted|supported|recognized|expected)|invalid|bad"
    r"|not (?:an? )?(?:known|valid|accepted|supported|permitted|allowed|recognized))[_ -]"
    r"(?:field|name|param(?:eter)?|argument|key|propert(?:y|ies)|attribute|member|option|input)s?\b",
    _FLAGS,
)
# A marker on an empty text block is a fault of the content: removing every marker does not fix what is empty, and
# does not show that the endpoint lacks prompt caching.
_EMPTY_TEXT: Final = re.compile(
    r"empty text block|text content block.*non-(?:empty|whitespace)|text.{0,40}must (?:be non-empty|not be empty)",
    _FLAGS,
)


def is_cache_marker_rejection(exc: Exception) -> bool:
    """Whether ``exc`` is an HTTP 400 in which the endpoint refuses a cache marker itself."""
    error = normalize_provider_error(exc)
    if error.status_code != 400:
        return False
    text = error.message
    if _MARKER_FIELD.search(text) is None or _EMPTY_TEXT.search(text) is not None:
        return False
    return _REFUSAL.search(text) is not None or _MEMBER_REFUSAL.search(text) is not None


def strip_cache_markers(message_dicts: MutableSequence[dict[str, object]]) -> int:
    """Remove every message-level and part-level ``cache_control`` from ``message_dicts``; how many were removed.

    A part is replaced by a copy, never edited: the part dict is the object the LangChain message holds, and the
    conversation's history keeps its markers.
    """
    removed = 0
    for message in message_dicts:
        if message.pop("cache_control", None) is not None:
            removed += 1
        content = message.get("content")
        if not isinstance(content, list):
            continue
        marked = [isinstance(part, Mapping) and "cache_control" in part for part in content]
        if not any(marked):
            continue
        message["content"] = [
            {key: value for key, value in part.items() if key != "cache_control"} if hit else part
            for part, hit in zip(content, marked, strict=True)
        ]
        removed += sum(marked)
    return removed


def recover_cache_markers(
    exc: Exception, message_dicts: MutableSequence[dict[str, object]], *, model: str, base_url: str
) -> bool:
    """Strip the markers of a request the endpoint of ``model`` refused and remember it; True when to retry.

    A request that carried no marker is not retried: the refusal is about something else.
    """
    if not is_cache_marker_rejection(exc) or strip_cache_markers(message_dicts) == 0:
        return False
    get_capability_learner().learn(
        normalize_model_capability_key(model, api_base=base_url),
        CAPABILITY_REJECTS_CACHE_CONTROL,
        True,
        ttl_seconds=_REFUSAL_MEMORY_SECONDS,
    )
    logger.warning(
        " %s refused prompt-cache markers; retrying without them and sending none there for %d minutes",
        model,
        _REFUSAL_MEMORY_SECONDS // 60,
    )
    return True


def drop_refused_cache_markers(message_dicts: MutableSequence[dict[str, object]], *, model: str, base_url: str) -> None:
    """Strip the markers from a request bound for an endpoint that already refused them."""
    endpoint = normalize_model_capability_key(model, api_base=base_url)
    if get_capability_learner().get(endpoint, CAPABILITY_REJECTS_CACHE_CONTROL, False) is True:
        strip_cache_markers(message_dicts)


class TransportChatModelCacheMarkerMixin:
    """Binds cache-marker recovery to the model and endpoint of the chat model."""

    if TYPE_CHECKING:
        _endpoint_identity: Callable[[], tuple[str, str]]

    def _drop_refused_cache_markers(self, message_dicts: MutableSequence[dict[str, object]]) -> None:
        model, base_url = self._endpoint_identity()
        drop_refused_cache_markers(message_dicts, model=model, base_url=base_url)

    def _recover_cache_markers(self, exc: Exception, message_dicts: MutableSequence[dict[str, object]]) -> bool:
        model, base_url = self._endpoint_identity()
        return recover_cache_markers(exc, message_dicts, model=model, base_url=base_url)
