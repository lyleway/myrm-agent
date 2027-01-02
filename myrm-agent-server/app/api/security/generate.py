"""Security Policy NL Generation API.

Provides a single endpoint that accepts natural language security policy
descriptions and returns generated SecurityConfig JSON with validation
and human-readable explanations.

[INPUT]
- myrm_agent_harness.agent.security.policy_generator (build_messages, parse, validate, explain)
- User's configured model via config loader
- myrm_agent_harness.toolkits.llms.text_completion::acomplete_text (POS: one-shot chat completion as text)

[OUTPUT]
- router: FastAPI APIRouter for POST /security/generate-policy

[POS]
Business-layer bridge between frontend NL input and harness-level policy generation.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from fastapi import APIRouter, HTTPException
from myrm_agent_harness.agent.security.policy_generator import (
    PolicyParseError,
    build_messages,
    explain_policy,
    parse_policy_response,
    validate_generated_policy,
)
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


async def acomplete_text(
    model: str,
    messages: Sequence[Mapping[str, object]],
    *,
    api_key: str | None = None,
    api_base: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    timeout: float | None = None,
) -> str:
    """Lazy text-completion seam: importing the LLM transport stays off the HTTP import path."""
    from myrm_agent_harness.toolkits.llms.text_completion import acomplete_text as _complete

    return await _complete(
        model,
        messages,
        api_key=api_key,
        api_base=api_base,
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=timeout,
    )

router = APIRouter(prefix="/security", tags=["security-policy-generator"])

if TYPE_CHECKING:
    from app.core.types import ModelConfig


class GeneratePolicyRequest(BaseModel):
    """Request body for NL policy generation."""

    text: str = Field(..., min_length=2, max_length=2000, description="Natural language policy description")
    current_config: dict[str, object] | None = Field(None, description="Current SecurityConfig for context-aware generation")
    model_selection: dict[str, str] | None = Field(None, description="Optional model override: {providerId, model}")


class PolicyWarningResponse(BaseModel):
    """A single validation warning."""

    message: str
    severity: str
    field: str


class GeneratePolicyResponse(BaseModel):
    """Response from NL policy generation."""

    generated_config: dict[str, object]
    explanation_zh: str
    explanation_en: str
    warnings: list[PolicyWarningResponse]
    is_valid: bool


@router.post("/generate-policy", response_model=GeneratePolicyResponse)
async def generate_policy(req: GeneratePolicyRequest) -> GeneratePolicyResponse:
    """Generate security policy from natural language description.

    Calls LLM to convert NL input into structured SecurityConfig,
    then validates and explains the result.
    """
    model_cfg = await _resolve_model(req.model_selection)

    messages = build_messages(req.text, req.current_config)

    try:
        raw_output = await acomplete_text(
            model_cfg.model,
            messages,
            api_key=model_cfg.api_key,
            api_base=model_cfg.base_url or None,
            temperature=0.1,
            max_tokens=1500,
            timeout=30,
        )
    except Exception as exc:
        logger.error("Policy generation LLM call failed: %s", exc)
        raise HTTPException(
            status_code=502,
            detail="LLM call failed",
        ) from exc

    try:
        generated = parse_policy_response(raw_output)
    except PolicyParseError as exc:
        logger.warning("Policy generation parse failed: %s", exc)
        raise HTTPException(
            status_code=422,
            detail="Failed to parse LLM response",
        ) from exc

    is_valid, warnings = validate_generated_policy(generated, req.current_config)
    explanation_zh = explain_policy(generated, locale="zh")
    explanation_en = explain_policy(generated, locale="en")

    return GeneratePolicyResponse(
        generated_config=generated,
        explanation_zh=explanation_zh,
        explanation_en=explanation_en,
        warnings=[PolicyWarningResponse(message=w.message, severity=w.severity, field=w.field) for w in warnings],
        is_valid=is_valid,
    )


async def _resolve_model(selection: dict[str, str] | None) -> "ModelConfig":
    """Resolve LLM model config for policy generation.

    Uses user-provided selection, or falls back to the user's default model.
    Returns the full ModelConfig, including the api_key.
    """
    from myrm_agent_harness.api.config import ModelIdentity

    from app.core.channel_bridge.config_loader import load_user_configs
    from app.core.channel_bridge.model_resolver import (
        _fallback_model_from_providers,
        _to_route_model_id,
        resolve_custom_model_pricing,
    )
    from app.core.types import ModelConfig

    configs = await load_user_configs()

    if selection:
        provider_id = selection.get("providerId", "")
        model_name = selection.get("model", "")
        if provider_id and model_name:
            route_model_id = _to_route_model_id(provider_id, model_name, None)
            fallback = _fallback_model_from_providers(configs.providers_dict)
            identity = ModelIdentity.from_provider_model(provider_id, model_name)
            pricing = resolve_custom_model_pricing(route_model_id, configs.providers_dict, identity=identity)
            return ModelConfig(
                model=route_model_id,
                api_key=fallback.api_key,
                base_url=fallback.base_url,
                model_identity=identity,
                model_pricing=pricing,
            )

    try:
        return _fallback_model_from_providers(configs.providers_dict)
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail="No available LLM model",
        ) from exc
