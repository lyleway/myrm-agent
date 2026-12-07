"""Provider profiles and route resolution for the model transport.

[INPUT]
- transport.endpoint (POS: the grammar that reduces a user's address to a root and a query)

[OUTPUT]
- ProviderProfile: what one provider needs on the wire (protocol, default endpoint, credential variables, body quirks)
- PROFILES: the built-in providers keyed by the first segment of a ``segment/model`` id
- Route / resolve_route: the profile, bare model id, endpoint, endpoint query and credential one call resolves to
- endpoint_of: the root and query a profile's wire builds on, from the address a user gave
- UnsupportedProviderError: the model names a provider this transport cannot reach

[POS]
Data-driven provider knowledge. Adding an OpenAI-compatible provider is one entry here; a provider with its
own protocol additionally gets a wire module. The ``segment/model`` id is the form that settings and saved model
selections store. Provider resolution is an explicit table, never a hidden rule.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final, Literal

from myrm_agent_harness.toolkits.llms.transport.endpoint import (
    NO_QUERY,
    Endpoint,
    InvalidEndpointError,
    parse_wire_endpoint,
)

Wire = Literal["openai_chat", "azure_openai", "anthropic", "gemini", "ollama", "bedrock"]
TextFlattening = Literal["never", "text_only", "always"]
# Whether a per-provider rule is in force on a call: never, always, or only when the call goes to a custom endpoint
# (a gateway or relay that may front a model the provider's own address would not).
EndpointRule = Literal["never", "always", "custom_base"]

_EMPTY: Final[Mapping[str, object]] = MappingProxyType({})

# OpenAI reasoning families reject `max_tokens` and any temperature other than 1.
_OPENAI_REASONING_MODEL: Final = re.compile(r"^(?:o[1-9]\d*(?:[-.]|$)|gpt-5(?!.*chat)|codex)", re.IGNORECASE)


class UnsupportedProviderError(ValueError):
    """The model id names a provider that has no transport."""


@dataclass(frozen=True, slots=True)
class ProviderProfile:
    """Wire-level facts of one provider."""

    id: str
    wire: Wire = "openai_chat"
    base_url: str | None = None
    api_key_env: tuple[str, ...] = ()
    # Variables that name the endpoint when the caller passes none, strongest first; each belongs to this provider
    # alone, so one provider's setting never redirects another.
    api_base_env: tuple[str, ...] = ()
    # Variables that name the Azure API version when the caller passes none, strongest first.
    api_version_env: tuple[str, ...] = ()
    # The path the provider's API lives under: a custom endpoint that stops short of it (a bare host, a gateway prefix)
    # gets it appended, so ``https://gw.example`` and ``https://gw.example/v1`` reach the same API.
    api_path: str = ""
    # Providers whose API rejects ``content`` arrays of text parts get a plain string instead.
    flatten_text: TextFlattening = "never"
    # Body fields the provider needs on every chat call (merged under the caller's own).
    extra_body: Mapping[str, object] = field(default=_EMPTY)
    # Models matching this pattern use `max_completion_tokens` and accept only temperature 1.
    reasoning_model: re.Pattern[str] | None = None
    # Whether the chat endpoint accepts ``cache_control`` marks on messages and tools; where the rule is off they are
    # stripped.
    cache_control: EndpointRule = "never"
    # Whether the call folds every system message after the first into the adjacent user message, because the serving
    # engine's chat template may reject or drop a system message that is not first.
    fold_system: EndpointRule = "never"
    # Whether the provider serves the OpenAI Responses endpoint next to chat completions.
    responses: bool = False


def _profile(
    id: str,
    base_url: str | None,
    *env: str,
    base_env: tuple[str, ...] = (),
    version_env: tuple[str, ...] = (),
    api_path: str = "",
    wire: Wire = "openai_chat",
    flatten_text: TextFlattening = "never",
    extra_body: Mapping[str, object] = _EMPTY,
    reasoning_model: re.Pattern[str] | None = None,
    cache_control: EndpointRule = "never",
    fold_system: EndpointRule = "never",
    responses: bool = False,
) -> ProviderProfile:
    return ProviderProfile(
        id=id,
        wire=wire,
        base_url=base_url,
        api_key_env=env,
        api_base_env=base_env,
        api_version_env=version_env,
        api_path=api_path,
        flatten_text=flatten_text,
        extra_body=extra_body,
        reasoning_model=reasoning_model,
        cache_control=cache_control,
        fold_system=fold_system,
        responses=responses,
    )


PROFILES: Final[dict[str, ProviderProfile]] = {
    p.id: p
    for p in (
        _profile(
            "openai",
            "https://api.openai.com/v1",
            "OPENAI_API_KEY",
            base_env=("OPENAI_BASE_URL", "OPENAI_API_BASE"),
            reasoning_model=_OPENAI_REASONING_MODEL,
            cache_control="custom_base",
            fold_system="custom_base",
            responses=True,
        ),
        _profile(
            "azure",
            None,
            "AZURE_API_KEY",
            "AZURE_OPENAI_API_KEY",
            base_env=("AZURE_API_BASE", "AZURE_OPENAI_ENDPOINT"),
            version_env=("AZURE_API_VERSION",),
            wire="azure_openai",
            reasoning_model=_OPENAI_REASONING_MODEL,
            cache_control="always",
            responses=True,
        ),
        _profile(
            "anthropic",
            "https://api.anthropic.com",
            "ANTHROPIC_API_KEY",
            base_env=("ANTHROPIC_API_BASE", "ANTHROPIC_BASE_URL"),
            wire="anthropic",
        ),
        _profile(
            "gemini",
            "https://generativelanguage.googleapis.com/v1beta",
            "GEMINI_API_KEY",
            "GOOGLE_API_KEY",
            base_env=("GEMINI_API_BASE",),
            wire="gemini",
        ),
        _profile(
            "ollama",
            "http://localhost:11434",
            "OLLAMA_API_KEY",
            base_env=("OLLAMA_API_BASE",),
            wire="ollama",
            fold_system="always",
        ),
        # No fixed endpoint: Bedrock is reached per region, which the wire reads from the model ARN or the AWS variables.
        _profile("bedrock", None, "AWS_BEARER_TOKEN_BEDROCK", wire="bedrock"),
        _profile(
            "deepseek",
            "https://api.deepseek.com",
            "DEEPSEEK_API_KEY",
            base_env=("DEEPSEEK_API_BASE",),
            flatten_text="always",
        ),
        _profile(
            "openrouter",
            "https://openrouter.ai/api/v1",
            "OPENROUTER_API_KEY",
            "OR_API_KEY",
            base_env=("OPENROUTER_API_BASE",),
            extra_body=MappingProxyType({"usage": {"include": True}}),
            cache_control="always",
            fold_system="always",
            responses=True,
        ),
        _profile(
            "zai", "https://api.z.ai/api/paas/v4", "ZAI_API_KEY", base_env=("ZAI_API_BASE",), cache_control="always"
        ),
        _profile("xai", "https://api.x.ai/v1", "XAI_API_KEY", base_env=("XAI_API_BASE",), responses=True),
        _profile(
            "moonshot",
            "https://api.moonshot.ai/v1",
            "MOONSHOT_API_KEY",
            base_env=("MOONSHOT_API_BASE",),
            flatten_text="text_only",
        ),
        _profile(
            "lm_studio",
            "http://localhost:1234/v1",
            "LM_STUDIO_API_KEY",
            base_env=("LM_STUDIO_API_BASE",),
            fold_system="always",
        ),
        _profile("mistral", "https://api.mistral.ai/v1", "MISTRAL_API_KEY", api_path="/v1", flatten_text="text_only"),
        _profile(
            "together_ai",
            "https://api.together.xyz/v1",
            "TOGETHERAI_API_KEY",
            "TOGETHER_API_KEY",
            "TOGETHER_AI_API_KEY",
            base_env=("TOGETHER_AI_API_BASE",),
        ),
        _profile(
            "volcengine",
            "https://ark.cn-beijing.volces.com/api/v3",
            "VOLCENGINE_API_KEY",
            "ARK_API_KEY",
            base_env=("VOLCENGINE_API_BASE",),
            responses=True,
        ),
        _profile(
            "fireworks_ai",
            "https://api.fireworks.ai/inference/v1",
            "FIREWORKS_API_KEY",
            "FIREWORKS_AI_API_KEY",
            "FIREWORKSAI_API_KEY",
            base_env=("FIREWORKS_API_BASE",),
        ),
        _profile(
            "minimax",
            "https://api.minimax.io/v1",
            "MINIMAX_API_KEY",
            base_env=("MINIMAX_API_BASE",),
            api_path="/v1",
            cache_control="always",
        ),
        _profile("groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY", base_env=("GROQ_API_BASE",)),
        _profile(
            "dashscope",
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "DASHSCOPE_API_KEY",
            base_env=("DASHSCOPE_API_BASE",),
            cache_control="always",
        ),
        _profile(
            "perplexity",
            "https://api.perplexity.ai",
            "PERPLEXITYAI_API_KEY",
            "PERPLEXITY_API_KEY",
            base_env=("PERPLEXITY_API_BASE",),
        ),
        _profile(
            "cohere_chat",
            "https://api.cohere.ai/compatibility/v1",
            "COHERE_API_KEY",
            "CO_API_KEY",
            base_env=("COHERE_API_BASE",),
        ),
        _profile(
            "cerebras",
            "https://api.cerebras.ai/v1",
            "CEREBRAS_API_KEY",
            base_env=("CEREBRAS_API_BASE",),
            fold_system="always",
        ),
        _profile("xiaomi_mimo", "https://api.xiaomimimo.com/v1", "XIAOMI_MIMO_API_KEY"),
    )
}

_UNSUPPORTED: Final = frozenset({"replicate"})

# A model id without a provider segment: the family prefix names the first-party provider.
_BARE_MODEL_PROVIDER: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (re.compile(r"^(?:gpt-|o[1-9]|chatgpt-|codex|text-embedding-|gpt-image)", re.IGNORECASE), "openai"),
    (re.compile(r"^claude", re.IGNORECASE), "anthropic"),
    (re.compile(r"^gemini", re.IGNORECASE), "gemini"),
)


@dataclass(frozen=True, slots=True)
class Route:
    """Everything one model call resolves to before it is built."""

    profile: ProviderProfile
    model: str
    base_url: str | None
    api_key: str | None
    # The query the user's address carried (an Azure ``api-version``, a gateway's team id): the endpoint's own
    # ``default_query``, sent with the wires that call the address as it is.
    query: Mapping[str, str] = field(default=NO_QUERY)

    @property
    def first_party(self) -> bool:
        """Whether the call goes to the profile's own address, not to a gateway, relay or self-hosted endpoint."""
        return self.base_url == self.profile.base_url

    def applies(self, rule: EndpointRule) -> bool:
        """Whether a per-provider ``rule`` is in force on this call's address."""
        return rule == "always" or (rule == "custom_base" and not self.first_party)


def _bare_provider(model: str) -> str | None:
    for pattern, provider in _BARE_MODEL_PROVIDER:
        if pattern.match(model):
            return provider
    return None


def _split_model(model: str, custom_provider: str | None) -> tuple[str | None, str]:
    """(provider segment, bare model id) of ``model``; the segment is None when the id names none."""
    if custom_provider:
        prefix = f"{custom_provider}/"
        return custom_provider, model[len(prefix) :] if model.lower().startswith(prefix) else model
    head, sep, rest = model.partition("/")
    segment = head.lower()
    if sep and (segment in PROFILES or segment in _UNSUPPORTED):
        return segment, rest
    return None, model


def endpoint_of(profile: ProviderProfile, base_url: str | None) -> Endpoint | None:
    """The root and query ``profile``'s wire builds on; None for no address, an error for one that is no URL."""
    if not base_url or not base_url.strip():
        return None
    try:
        return parse_wire_endpoint(base_url, profile.wire, profile.api_path)
    except InvalidEndpointError as exc:
        raise UnsupportedProviderError(str(exc)) from exc


_OPENAI_BODY_WIRES: Final = frozenset({"openai_chat", "azure_openai"})


def speaks_openai_body(model: str, *, custom_llm_provider: str | None = None, api_base: str | None = None) -> bool:
    """Whether the provider takes an OpenAI-shaped request body (so extra body fields may ride along as-is).

    Providers with their own protocol build the body from typed parameters and reject unknown top-level fields.
    A model that resolves to no provider is treated as OpenAI-compatible, the shape unknown endpoints use.
    """
    try:
        route = resolve_route(model, custom_llm_provider=custom_llm_provider, api_base=api_base)
    except UnsupportedProviderError:
        return True
    return route.profile.wire in _OPENAI_BODY_WIRES


def first_env(names: tuple[str, ...]) -> str | None:
    """The first non-empty environment variable among ``names``, strongest first."""
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    return None


def resolve_route(
    model: str,
    *,
    custom_llm_provider: str | None = None,
    api_base: str | None = None,
    api_key: str | None = None,
) -> Route:
    """Resolve ``model`` (``segment/id`` or a bare family id) to its profile, endpoint and credential.

    An explicit ``api_base`` / ``api_key`` wins; without one the provider's own environment variables
    (``api_base_env`` / ``api_key_env``) are read, then its default endpoint. A model whose segment is unknown is
    reached as an OpenAI-compatible endpoint when an ``api_base`` is given (self-hosted gateways, new providers);
    without one there is nothing to call and the id is rejected.
    """
    custom = (custom_llm_provider or "").strip().lower() or None
    segment, bare = _split_model(model, custom)
    segment = segment or _bare_provider(bare)

    if segment in _UNSUPPORTED:
        raise UnsupportedProviderError(f"Provider '{segment}' is not supported by the model transport")
    profile = PROFILES.get(segment) if segment else None
    if profile is None:
        if not api_base:
            raise UnsupportedProviderError(
                f"Cannot resolve a provider for model '{model}': use a 'provider/model' id from "
                f"{sorted(PROFILES)} or set an api_base for an OpenAI-compatible endpoint"
            )
        profile = ProviderProfile(
            id=segment or "openai_compatible", cache_control="always", fold_system="always", responses=True
        )
        bare = model if segment is None else bare

    endpoint = endpoint_of(profile, api_base or first_env(profile.api_base_env))
    return Route(
        profile=profile,
        model=bare,
        base_url=endpoint.root if endpoint else profile.base_url,
        api_key=api_key or first_env(profile.api_key_env),
        query=endpoint.query if endpoint else NO_QUERY,
    )
