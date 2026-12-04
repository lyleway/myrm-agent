"""OpenAI Realtime API support endpoints.

Provides ephemeral token generation, tool execution proxy, and transcript
persistence for the frontend WebRTC-based Realtime voice mode.

The Realtime mode connects the browser directly to OpenAI's Realtime API
via WebRTC (RTCPeerConnection), bypassing the server for audio streaming.
The server's role is limited to:
  1. Securely generating ephemeral client tokens (API key never exposed)
  2. Executing tool calls proxied from the Realtime session
  3. Background task lifecycle (run/cancel/status/steer) → Kanban via channel_bridge,
     reminders (set/cancel/list) → CronManager
  4. Persisting conversation transcripts to chat history

[INPUT]
- app.core.channel_bridge.config_loader::load_user_configs (POS: user config loader)
- app.api.voice.realtime_background::BACKGROUND_TOOL_HANDLERS (POS: voice background task and reminder lifecycle)
- app.api.voice.session_clock::with_session_clock (POS: the user's local time in the session instructions)
- app.services.agent.profile.profile_resolver (POS: Agent profile resolver)
- app.api.voice.voice_memory_context::voice_memory_context_from (POS: voice memory ACL SSOT)
- app.core.security.privacy_settings::privacy_agent_params (POS: persisted privacy switch → agent privacy params)
- app.api.voice.tool_catalog (POS: Realtime tool declarations + memory_search_tool)
- app.core.utils.errors::validation_error (POS: HTTP 400 factory)
- app.core.utils.session_id::is_safe_session_id (POS: safe chat_id whitelist guard)

[OUTPUT]
- router: FastAPI APIRouter with Realtime voice endpoints

[POS]
OpenAI Realtime API integration endpoints. Enables sub-300ms voice latency
by connecting browser directly to OpenAI via WebRTC.
"""

from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.dependencies import verify_voice_enabled
from app.api.voice.session_clock import with_session_clock
from app.api.voice.tool_catalog import RealtimeToolDef, build_realtime_tools
from app.api.voice.voice_memory_context import voice_memory_context_from
from app.core.security.privacy_settings import privacy_agent_params
from app.core.utils.errors import validation_error
from app.core.utils.session_id import is_safe_session_id

logger = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(verify_voice_enabled)])

_OPENAI_REALTIME_SESSIONS_URL = "https://api.openai.com/v1/realtime/sessions"
_DEFAULT_REALTIME_MODEL = "gpt-realtime-2"
_DEFAULT_REALTIME_VOICE = "verse"

REALTIME_VOICES = (
    "alloy",
    "ash",
    "ballad",
    "cedar",
    "coral",
    "echo",
    "marin",
    "sage",
    "shimmer",
    "verse",
)


class RealtimeTokenRequest(BaseModel):
    agent_id: str | None = None
    voice: str | None = None
    model: str | None = None
    timezone: str | None = None  # IANA name of the user's zone; the session is told the local time in it


class RealtimeTokenResponse(BaseModel):
    client_secret: str
    model: str
    voice: str
    expires_at: int | None = None
    instructions: str | None = None
    tools: list[RealtimeToolDef] = []


class RealtimeToolExecRequest(BaseModel):
    tool_name: str
    arguments: dict[str, object]
    agent_id: str | None = None
    chat_id: str | None = None


class RealtimeToolExecResponse(BaseModel):
    # Every handler answers with text (the tool's reply, or a JSON document as text), or None together with `error`.
    result: str | None
    error: str | None = None


class RealtimeTranscriptRequest(BaseModel):
    chat_id: str
    entries: list[dict[str, str]]


@router.post("/realtime-token", response_model=RealtimeTokenResponse)
async def create_realtime_token(req: RealtimeTokenRequest) -> RealtimeTokenResponse:
    """Generate an ephemeral client secret for OpenAI Realtime WebRTC connection."""
    import httpx

    from app.core.channel_bridge.config_loader import load_user_configs
    from app.services.agent.profile.profile_resolver import get_agent_profile_resolver

    configs = await load_user_configs()
    providers = configs.providers_dict or {}

    openai_key = _extract_openai_api_key(providers)
    if not openai_key:
        raise HTTPException(
            status_code=400,
            detail="OpenAI API key not configured. Add it in Settings > Providers.",
        )

    resolver = get_agent_profile_resolver()
    agent_id = req.agent_id or "builtin-general"
    profile = await resolver.resolve(agent_id)

    model = req.model or _DEFAULT_REALTIME_MODEL
    if profile and profile.model and "realtime" in profile.model:
        model = profile.model

    voice = req.voice or _DEFAULT_REALTIME_VOICE
    voice_dict = configs.voice_dict or {}
    if not req.voice and voice_dict.get("ttsVoice"):
        configured_voice = str(voice_dict["ttsVoice"])
        if configured_voice in REALTIME_VOICES:
            voice = configured_voice

    instructions = with_session_clock(profile.system_prompt if profile and profile.system_prompt else None, req.timezone)

    memory_context = voice_memory_context_from(
        configs.personal_settings_dict or {},
        profile.enabled_builtin_tools if profile else (),
    )
    tools = build_realtime_tools(
        profile.enabled_builtin_tools if profile else (),
        memory_context,
    )

    openai_base = _extract_openai_base_url(providers)
    sessions_url = f"{openai_base}/realtime/sessions" if openai_base else _OPENAI_REALTIME_SESSIONS_URL

    session_payload: dict[str, object] = {
        "model": model,
        "voice": voice,
        "modalities": ["audio", "text"],
        "input_audio_transcription": {"model": "gpt-4o-mini-transcribe"},
        "turn_detection": {"type": "server_vad"},
    }
    if instructions:
        session_payload["instructions"] = instructions
    if tools:
        session_payload["tools"] = [
            {
                "type": t.type,
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            }
            for t in tools
        ]

    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            sessions_url,
            headers={
                "Authorization": f"Bearer {openai_key}",
                "Content-Type": "application/json",
            },
            json=session_payload,
        )

    if resp.status_code != 200:
        logger.error(
            "OpenAI Realtime session creation failed: %s %s",
            resp.status_code,
            resp.text[:200],
        )
        raise HTTPException(
            status_code=502,
            detail=f"OpenAI Realtime API error: {resp.status_code}",
        )

    data = resp.json()
    client_secret = data.get("client_secret", {})

    return RealtimeTokenResponse(
        client_secret=(client_secret.get("value", "") if isinstance(client_secret, dict) else str(client_secret)),
        model=model,
        voice=voice,
        expires_at=(client_secret.get("expires_at") if isinstance(client_secret, dict) else None),
        instructions=instructions,
        tools=tools,
    )


@router.post("/realtime-tool-exec", response_model=RealtimeToolExecResponse)
async def execute_realtime_tool(
    req: RealtimeToolExecRequest,
) -> RealtimeToolExecResponse:
    """Execute a tool call proxied from the Realtime WebRTC session.

    When the Realtime API emits a function_call, the frontend proxies it here.
    Uses a lightweight Agent invocation (single-tool mode) to execute the tool
    within the Agent's security and permission context.
    """
    if req.chat_id and not is_safe_session_id(req.chat_id):
        raise validation_error(f"Invalid chat_id: {req.chat_id!r}")

    from app.api.voice.realtime_background import BACKGROUND_TOOL_HANDLERS

    bg_handler = BACKGROUND_TOOL_HANDLERS.get(req.tool_name)
    if bg_handler is not None:
        return await bg_handler(req)

    from app.core.channel_bridge.config_loader import load_user_configs
    from app.services.agent.streaming import ai_agent_service_stream

    try:
        configs = await load_user_configs()
        providers = configs.providers_dict or {}

        from app.services.agent.profile.profile_resolver import (
            DEFAULT_ENABLED_BUILTIN_TOOLS,
            get_agent_profile_resolver,
        )

        agent_id = req.agent_id or "builtin-general"
        resolver = get_agent_profile_resolver()
        profile = await resolver.resolve(agent_id)
        enabled_builtin_tools = list(profile.enabled_builtin_tools) if profile else list(DEFAULT_ENABLED_BUILTIN_TOOLS)
        memory_settings = configs.personal_settings_dict or {}
        memory_context = voice_memory_context_from(memory_settings, enabled_builtin_tools)

        lite_query = (
            f"Execute tool '{req.tool_name}' with arguments: "
            f"{_safe_json_str(req.arguments)}. "
            "Return only the tool result, no additional commentary."
        )

        from app.core.channel_bridge.config_parsers import (
            extract_lite_model_config,
            extract_retrieval_models,
        )

        lite_model = extract_lite_model_config(providers)
        embedding_cfg, reranker_cfg = extract_retrieval_models(configs.retrieval_dict)

        from app.ai_agents.agents import GeneralAgentParams
        from app.core.agent.tool_description_locale import resolve_agent_params_locale
        from app.services.agent.resolve_enable_web_fetch import resolve_enable_web_fetch

        _ensure_model_rebuild_for_tool_exec()

        agent_security_raw = (
            {str(k): v for k, v in profile.security_overrides.items()} if profile and profile.security_overrides else None
        )

        params = GeneralAgentParams(
            query=lite_query,
            model_cfg=lite_model or configs.model_cfg,
            chat_id=req.chat_id or "realtime-tool",
            message_id=f"rt-tool-{req.tool_name}",
            agent_id=agent_id,
            channel_name="realtime_voice",
            providers_dict=providers,
            embedding_config=embedding_cfg,
            reranker_config=reranker_cfg,
            enable_memory=memory_context.enable_memory,
            enable_conversation_search=memory_context.enable_conversation_search,
            enable_wiki=memory_context.enable_wiki,
            enable_web_fetch=resolve_enable_web_fetch(agent_security_raw),
            fetch_raw_webpage=bool(memory_settings.get("fetchRawWebpage")),
            enable_memory_auto_extraction=bool(memory_settings.get("enableMemoryAutoExtraction", True)),
            # The agent applies the policy it was built with once more when it first runs, after the per-turn reload,
            # so the saved config has to be among the build's inputs: without it the first run of a tool call judges
            # approvals by the default policy (default countdown seconds, no saved rules or YOLO choice).
            security_config_raw=configs.security_config_dict,
            agent_security_raw=agent_security_raw,
            locale=resolve_agent_params_locale(
                personal_settings=memory_settings,
                channel="realtime_voice",
            ),
            **privacy_agent_params(memory_settings),
        )

        from app.ai_agents.event_log_injector import (
            inject_event_log_config,
            resolve_voice_realtime_session_id,
        )

        voice_realtime_sid = resolve_voice_realtime_session_id(req.chat_id)
        inject_event_log_config(params, session_id_override=voice_realtime_sid)

        from app.services.agent.runtime_context import (
            build_agent_runtime_context,
            resolve_stream_execution_mode,
        )

        extra_context = await build_agent_runtime_context(execution_mode=resolve_stream_execution_mode())
        result_parts: list[str] = []
        async for event in ai_agent_service_stream(params, extra_context=extra_context):
            if event.get("type") == "message":
                chunk = str(event.get("data", ""))
                if chunk:
                    result_parts.append(chunk)

        return RealtimeToolExecResponse(result="".join(result_parts) or "Done")
    except Exception as exc:
        logger.warning("Realtime tool execution failed: %s(%s)", req.tool_name, exc)
        return RealtimeToolExecResponse(
            result=None,
            error="Tool execution failed",
        )


@router.post("/realtime-transcript")
async def persist_realtime_transcript(
    req: RealtimeTranscriptRequest,
) -> dict[str, bool]:
    """Persist voice conversation transcript entries to chat history."""
    from datetime import datetime, timezone

    from app.services.chat import ChatService

    try:
        now = datetime.now(tz=timezone.utc)
        tz_name = "UTC"
        for entry in req.entries:
            role = entry.get("role", "user")
            text = entry.get("text", "")
            if not text.strip():
                continue
            await ChatService.append_message(
                chat_id=req.chat_id,
                role=role,
                content=text,
                sent_at=now,
                sent_timezone=tz_name,
                extra_data={"source": "realtime_voice"},
            )
        return {"ok": True}
    except Exception as exc:
        logger.warning("Transcript persistence failed: %s", exc)
        raise HTTPException(status_code=500, detail="Transcript persistence failed") from exc


def _find_openai_provider(providers: dict[str, object]) -> dict[str, object] | None:
    """Locate the OpenAI provider inside a saved providers config (``{"providers": [...]}``).

    Providers persist as a list of ``ProviderConfig`` (see frontend ``providerTypes.ts``), each
    with ``id`` / ``apiUrl`` / ``apiKeys: [{key, isActive}]`` — not a dict keyed by id.
    """
    provider_list = providers.get("providers")
    if not isinstance(provider_list, list):
        return None
    for provider in provider_list:
        if isinstance(provider, dict) and "openai" in str(provider.get("id", "")).lower():
            return provider
    return None


def _extract_openai_api_key(providers: dict[str, object]) -> str | None:
    """Return the active OpenAI key (a relay virtual key under SaaS zero-secret mode)."""
    provider = _find_openai_provider(providers)
    if provider is None:
        return None
    api_keys = provider.get("apiKeys")
    if not isinstance(api_keys, list):
        return None
    fallback: str | None = None
    for entry in api_keys:
        if not isinstance(entry, dict):
            continue
        key = entry.get("key")
        if not isinstance(key, str) or not key.strip():
            continue
        if entry.get("isActive"):
            return key.strip()
        fallback = fallback or key.strip()
    return fallback


def _extract_openai_base_url(providers: dict[str, object]) -> str | None:
    """Return the OpenAI base URL (the relay endpoint under SaaS zero-secret mode).

    The configured ``apiUrl`` already carries the API version segment (e.g. ``/v1``), so callers
    append only the resource path — never a second ``/v1`` — keeping direct and relay modes aligned.
    """
    provider = _find_openai_provider(providers)
    if provider is None:
        return None
    api_url = provider.get("apiUrl")
    if isinstance(api_url, str) and api_url.strip():
        return api_url.strip().rstrip("/")
    return None


def _safe_json_str(obj: object) -> str:
    """Serialize to JSON string safely."""

    try:
        return json.dumps(obj, ensure_ascii=False, default=str)
    except Exception:
        return str(obj)


_tool_exec_model_rebuilt = False


def _ensure_model_rebuild_for_tool_exec() -> None:
    """One-time Pydantic model rebuild for tool-exec endpoint."""
    global _tool_exec_model_rebuilt  # noqa: PLW0603
    if _tool_exec_model_rebuilt:
        return
    from myrm_agent_harness.toolkits.retriever.embedding.factory import (
        EmbeddingConfig,
    )
    from myrm_agent_harness.toolkits.retriever.reranker.factory import (
        RerankerConfig,
    )

    from app.ai_agents.agents import GeneralAgentParams

    GeneralAgentParams.model_rebuild(
        _types_namespace={
            "EmbeddingConfig": EmbeddingConfig,
            "RerankerConfig": RerankerConfig,
        }
    )
    _tool_exec_model_rebuilt = True
