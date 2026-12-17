"""OpenAI Chat Completions wire: request building, response and stream decoding.

[INPUT]
- transport.profile (POS: Route / ProviderProfile — endpoint, credential and per-provider body quirks)
- transport.params (POS: CallOptions split of the call's keyword arguments)
- transport.http (POS: PreparedRequest, StreamDecoder)
- transport.frames (POS: the JSON payload of a stream frame)

[OUTPUT]
- prepare: a PreparedRequest for ``/chat/completions`` (OpenAI, Azure OpenAI and every OpenAI-compatible provider)
- parse: the provider's JSON answer as the chat.completion dict the adapter consumes; a failure sent in its place raises
- decoder: the SSE decoder yielding chat.completion.chunk dicts; a failure sent in the stream raises
- openai_endpoint: URL, query (the endpoint's own plus the Azure version) and auth headers for an OpenAI-family path
  (shared with the Responses wire)

[POS]
The wire most providers speak. The adapter's messages and parameters are already OpenAI-shaped, so building is
a few deterministic rules: provider body defaults, the reasoning-model parameter names, text-content flattening
for APIs that reject content arrays, the removal of message fields only other wires read (signed reasoning blocks,
the message-level cache marker), and ``extra_body`` laid over the typed fields. Responses are returned as the
provider sent them, with two corrections: cache reads a provider reports at the top level of ``usage`` (DeepSeek's
``prompt_cache_hit_tokens``, Anthropic-style ``cache_read_input_tokens`` from gateways) are also reported where every
usage reader looks for them (``prompt_tokens_details.cached_tokens``), and a failure the provider sends with a 200
status (an ``error`` object, MiniMax's ``base_resp`` code, an ``error`` finish reason) is raised, never read as an
answer. The adapter reads the dict directly, so nothing is re-parsed into SDK models; ``chat_shape`` evens out the
shape differences between gateways afterwards.
Azure OpenAI addresses a deployment: chat goes to ``/openai/deployments/{model}``, the Responses API to ``/openai/v1``
for the ``preview``, ``latest`` and ``v1`` versions and to ``/openai`` for a dated one. The ``api-version`` is the
call's, else the one the endpoint address carried (chat only), else ``AZURE_API_VERSION`` (chat only), else
``AZURE_DEFAULT_API_VERSION`` (the Responses API defaults to ``preview``). A resource key travels as ``api-key``; a
Microsoft Entra token, when given, is the only credential sent. Any other query the endpoint address carried is sent
with every request built on it.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Final
from urllib.parse import urlsplit

from myrm_agent_harness.core.thinking_blocks import THINKING_BLOCKS_KEY
from myrm_agent_harness.toolkits.llms.transport.capabilities import keeps_temperature_without_reasoning
from myrm_agent_harness.toolkits.llms.transport.errors import BASE_RESP_STATUS, LLMAnswerError
from myrm_agent_harness.toolkits.llms.transport.frames import json_frame
from myrm_agent_harness.toolkits.llms.transport.http import Chunk, PreparedRequest, StreamDecoder
from myrm_agent_harness.toolkits.llms.transport.params import CallOptions, merge_headers, split_params
from myrm_agent_harness.toolkits.llms.transport.profile import (
    ProviderProfile,
    Route,
    UnsupportedProviderError,
    first_env,
)
from myrm_agent_harness.toolkits.llms.transport.retry import DEFAULT_RETRIES
from myrm_agent_harness.toolkits.llms.transport.system_messages import single_system_message

logger = logging.getLogger(__name__)

# A preview version, because the stable ones lack what current deployments take (``reasoning_effort`` arrived with
# 2024-12-01-preview).
AZURE_DEFAULT_API_VERSION: Final = "2025-02-01-preview"
# The Responses API is served from Azure's versionless ``/openai/v1`` route, where ``preview`` selects its current
# surface; a dated version addresses the older ``/openai`` route.
_AZURE_RESPONSES_API_VERSION: Final = "preview"
_AZURE_V1_VERSIONS: Final = frozenset({"preview", "latest", "v1"})
_OFFICIAL_HOST = "api.openai.com"
_TOP_LEVEL_CACHE_READ_KEYS = ("prompt_cache_hit_tokens", "cache_read_input_tokens")
# Finish reasons that say the provider cut the answer off, with the HTTP status the cut stands for (``None``: no hint).
# OpenRouter ends an answer whose upstream broke with ``error``; DeepSeek documents ``insufficient_system_resource`` and
# ``aborted`` for a request its inference system interrupted, which a retry fixes.
_CUT_OFF_FINISH: Final[dict[str, int | None]] = {"error": None, "insufficient_system_resource": 503, "aborted": 503}


def _flatten_text(messages: Sequence[Mapping[str, object]], mode: str) -> list[dict[str, object]]:
    """Turn ``content`` arrays into plain strings for APIs that reject arrays (text parts concatenated)."""
    result: list[dict[str, object]] = []
    for message in messages:
        content = message.get("content")
        if mode == "never" or not isinstance(content, list):
            result.append(dict(message))
            continue
        parts = [p for p in content if isinstance(p, dict)]
        if mode == "text_only" and any(p.get("type") != "text" for p in parts):
            result.append(dict(message))
            continue
        if mode == "always" and any(p.get("type") != "text" for p in parts):
            logger.warning("Dropping non-text content parts: the provider API accepts text only")
        text = "".join(str(p["text"]) for p in parts if p.get("text"))
        result.append({**message, "content": text} if text else dict(message))
    return result


def _strip_cache_control(value: object) -> object:
    if isinstance(value, list):
        return [_strip_cache_control(item) for item in value]
    if isinstance(value, Mapping):
        return _strip_mapping(value)
    return value


def _strip_mapping(mapping: Mapping[str, object]) -> dict[str, object]:
    """``mapping`` with every nested ``cache_control`` mark removed: providers that do not know it reject the field."""
    return {k: _strip_cache_control(v) for k, v in mapping.items() if k != "cache_control"}


def _speaks_developer_role(route: Route) -> bool:
    """Only the vendor's own API is known to take the ``developer`` role; gateways and compatible APIs get ``system``."""
    return route.profile.id == "openai" and urlsplit(route.base_url or "").hostname == _OFFICIAL_HOST


def _demote_developer(messages: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
    return [{**m, "role": "system"} if m.get("role") == "developer" else dict(m) for m in messages]


def _reasoning_effort(body: Mapping[str, object]) -> object:
    """The effort a Chat Completions (``reasoning_effort``) or Responses (``reasoning.effort``) body asks for."""
    reasoning = body.get("reasoning")
    return reasoning.get("effort") if isinstance(reasoning, Mapping) else body.get("reasoning_effort")


def drop_unsupported_temperature(profile: ProviderProfile, model: str, body: dict[str, object]) -> None:
    """Reasoning families accept no temperature other than 1, except while a model that can stop reasoning does."""
    if (
        profile.reasoning_model is None
        or not profile.reasoning_model.match(model)
        or body.get("temperature") in (None, 1, 1.0)
    ):
        return
    if _reasoning_effort(body) in (None, "none") and keeps_temperature_without_reasoning(model):
        return
    body.pop("temperature")


def _apply_reasoning_model_rules(profile: ProviderProfile, model: str, body: dict[str, object]) -> None:
    """Reasoning families take `max_completion_tokens` in place of `max_tokens`."""
    if profile.reasoning_model is None or not profile.reasoning_model.match(model):
        return
    if "max_tokens" in body:
        body.setdefault("max_completion_tokens", body.pop("max_tokens"))
    drop_unsupported_temperature(profile, model, body)


def openai_endpoint(route: Route, opts: CallOptions, path: str) -> tuple[str, dict[str, str], dict[str, str]]:
    """(URL, query, headers) for ``path`` under the route's OpenAI-family endpoint."""
    base = route.base_url
    if not base:
        raise UnsupportedProviderError(f"Provider '{route.profile.id}' needs an api_base: it has no default endpoint")
    headers: dict[str, str] = {}
    query: dict[str, str] = dict(route.query)
    if route.profile.wire == "azure_openai":
        if path == "/responses":  # the Responses API addresses the model in the body, not by deployment
            # The version of a chat address (the environment's, the portal's Target URI) belongs to the chat API; the
            # Responses API has a default of its own.
            version = opts.api_version or _AZURE_RESPONSES_API_VERSION
            url = f"{base}{'/openai/v1' if version in _AZURE_V1_VERSIONS else '/openai'}{path}"
        else:
            version = (
                opts.api_version
                or route.query.get("api-version")
                or first_env(route.profile.api_version_env)
                or AZURE_DEFAULT_API_VERSION
            )
            url = f"{base}/openai/deployments/{route.model}{path}"
        query["api-version"] = version
        if opts.azure_ad_token:  # a Microsoft Entra token, when given, is the credential; the resource key is not sent
            headers["Authorization"] = f"Bearer {opts.azure_ad_token}"
        elif route.api_key:
            headers["api-key"] = route.api_key
    else:
        url = f"{base}{path}"
        if route.api_key:
            headers["Authorization"] = f"Bearer {route.api_key}"
        if opts.organization and route.profile.id == "openai":
            headers["OpenAI-Organization"] = opts.organization
    return url, query, merge_headers(headers, opts.headers)


# Message fields that only the Anthropic and Bedrock wires read. A strict OpenAI-shaped API rejects the unknown field,
# and a tolerant one would receive earlier messages whose bytes differ from one request to the next, because the cache
# marker follows the newest turn.
_FOREIGN_MESSAGE_KEYS: Final = frozenset({THINKING_BLOCKS_KEY, "cache_control"})


def _without_foreign_message_keys(messages: Sequence[Mapping[str, object]]) -> list[Mapping[str, object]]:
    """The messages without the signed reasoning blocks and the message-level cache marker of the other wires.

    Part-level markers inside ``content`` are the caller's own and follow the route's ``cache_control`` rule.
    """
    return [
        {key: value for key, value in message.items() if key not in _FOREIGN_MESSAGE_KEYS}
        if not _FOREIGN_MESSAGE_KEYS.isdisjoint(message)
        else message
        for message in messages
    ]


def prepare(route: Route, messages: Sequence[Mapping[str, object]], params: Mapping[str, object]) -> PreparedRequest:
    opts = split_params(params)
    profile = route.profile
    params_body = opts.body
    messages = _without_foreign_message_keys(messages)
    if not route.applies(profile.cache_control):
        messages = [_strip_mapping(m) for m in messages]
        params_body = _strip_mapping(params_body)
    if not _speaks_developer_role(route):
        messages = _demote_developer(messages)
    if route.applies(profile.fold_system):
        messages = single_system_message(messages)
    body: dict[str, object] = {"model": route.model, "messages": _flatten_text(messages, profile.flatten_text)}
    body.update(params_body)
    if not opts.stream:
        body.pop("stream", None)
        body.pop("stream_options", None)  # the API rejects stream options on a non-streaming call
    for key, value in profile.extra_body.items():
        body.setdefault(key, value)
    _apply_reasoning_model_rules(profile, route.model, body)
    body.update(opts.extra_body)
    url, query, headers = openai_endpoint(route, opts, "/chat/completions")
    return PreparedRequest(
        provider=profile.id,
        url=url,
        headers=headers,
        body=body,
        timeout=opts.timeout,
        proxy=opts.proxy,
        stream=opts.stream,
        query=query,
        retries=DEFAULT_RETRIES,
    )


def _report_cache_hits(payload: dict[str, object]) -> None:
    """Mirror a top-level cache-read count of ``usage`` into ``prompt_tokens_details.cached_tokens``."""
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return
    hits = next(
        (
            value
            for key in _TOP_LEVEL_CACHE_READ_KEYS
            if isinstance(value := usage.get(key), int) and not isinstance(value, bool) and value > 0
        ),
        0,
    )
    if not hits:
        return
    details = usage.get("prompt_tokens_details")
    if not isinstance(details, dict):
        usage["prompt_tokens_details"] = {"cached_tokens": hits}
    elif not details.get("cached_tokens"):
        details["cached_tokens"] = hits


def _cut_off(reason: str) -> dict[str, object]:
    detail: dict[str, object] = {"message": f'the provider ended the answer with finish reason "{reason}"'}
    if status := _CUT_OFF_FINISH[reason]:
        detail["code"] = status
    return detail


def _failure(payload: Mapping[str, object]) -> dict[str, object] | None:
    """The failure an answer reports instead of a completion, in the shape ``LLMAnswerError`` reads; ``None`` if none.

    Providers report one in HTTP 200 as an ``error`` object (also next to ``choices``: a gateway that relays a failed
    upstream), as MiniMax's ``base_resp`` code with no choices, or as a finish reason that says the answer was cut off
    (OpenRouter's ``error``, whose detail may sit on the choice; DeepSeek's resource shortage). Reading any of them as
    an answer would hand the agent half an answer, or none.
    """
    if payload.get("error"):
        return dict(payload)
    base = payload.get("base_resp")
    status = base.get("status_code") if isinstance(base, Mapping) else None
    if isinstance(status, int) and status != 0 and not payload.get("choices"):
        message = f"{status}: {base.get('status_msg')}" if isinstance(base, Mapping) else str(status)
        return {"error": {"message": message, "code": BASE_RESP_STATUS.get(status, 500)}}
    choices = payload.get("choices")
    for choice in choices if isinstance(choices, list) else []:
        if not isinstance(choice, Mapping):
            continue
        reason = str(choice.get("finish_reason") or "").lower()
        if reason in _CUT_OFF_FINISH:
            return {"error": choice.get("error") or _cut_off(reason)}
    return None


def parse(route: Route, payload: dict[str, object]) -> dict[str, object]:
    if failure := _failure(payload):
        raise LLMAnswerError(route.profile.id, failure)
    _report_cache_hits(payload)
    return payload


class OpenAIChunkDecoder:
    """SSE ``data:`` events are chat.completion.chunk objects; ``[DONE]`` ends the stream."""

    __slots__ = ("_provider", "done")

    def __init__(self, provider: str) -> None:
        self._provider = provider
        self.done = False

    def feed(self, event: str | None, data: str) -> list[Chunk]:
        if data.strip() == "[DONE]":
            self.done = True
            return []
        chunk = json_frame(self._provider, data)
        if chunk is None:
            return []
        if failure := _failure(chunk):
            raise LLMAnswerError(self._provider, failure, stream=True)
        _report_cache_hits(chunk)
        return [chunk]

    def finish(self) -> list[Chunk]:
        return []


def decoder(route: Route) -> StreamDecoder:
    return OpenAIChunkDecoder(route.profile.id)
