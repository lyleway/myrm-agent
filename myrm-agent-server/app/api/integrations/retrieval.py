"""Retrieval service validation API.

[INPUT]
- myrm_agent_harness.toolkits.retriever.embedding.factory::get_embedding_service (POS: embedding service factory)
- myrm_agent_harness.toolkits.llms.errors::classify_failover_reason (POS: provider failure classifier)
- myrm_agent_harness.agent.errors.diagnostics.provider_words::provider_message, error_text (POS: The provider's words an error is read by and shown with)

[OUTPUT]
- validate_embedding: POST /embedding, embeds one short text through the configured provider

[POS]
Settings probes an embedding configuration with one real call before applying it. The probe goes through the
factory the product builds its service with, so what validates is what the product then reuses. A refused probe is
still an HTTP 200 carrying `success=False` and a message that names the cause, in the provider's own words when the failure
has no cause of its own here: the settings UI shows `message` as is.
Every probe carries a text no earlier call used, so no cache keyed by the text can answer it in place of the provider.
"""

from __future__ import annotations

import logging
import uuid

import httpx
from fastapi import APIRouter
from myrm_agent_harness.agent.errors.diagnostics.provider_words import error_text, provider_message
from myrm_agent_harness.toolkits.llms.errors import FailoverReason, classify_failover_reason
from myrm_agent_harness.toolkits.retriever.embedding.factory import EmbeddingConfig, get_embedding_service
from pydantic import BaseModel, Field

router = APIRouter()
logger = logging.getLogger(__name__)

_CAUSES: dict[FailoverReason, str] = {
    FailoverReason.AUTH_PERMANENT: "the provider rejected the API key",
    FailoverReason.MODEL_NOT_FOUND: "the provider does not know this model or endpoint",
    FailoverReason.RATE_LIMIT: "the provider rate-limited the request",
    FailoverReason.BILLING: "the provider account has no quota or balance left",
    FailoverReason.TIMEOUT: "the provider endpoint could not be reached",
    FailoverReason.TLS_CERTIFICATE: "the provider's TLS certificate was rejected",
}


class RetrievalProbeRequest(BaseModel):
    """Embedding configuration to probe."""

    model: str = Field(..., description="Model name in provider/model format")
    api_key: str = Field(..., description="API key")
    api_base: str | None = Field(default=None, description="Custom API endpoint")
    provider: str | None = Field(
        default=None, description="Retrieval provider id; the control plane reads it to find the upstream endpoint"
    )


class ValidationResult(BaseModel):
    """Outcome of a probe."""

    success: bool = Field(..., description="Whether the provider answered the probe")
    message: str = Field(..., description="Outcome naming the cause of a failure")
    error: str | None = Field(default=None, description="Exception text of a refused probe, without the API key")


def _probe_text() -> str:
    """A text no earlier call used.

    A cache keyed by model and input (an embedding service's own, a gateway's) would answer a repeated text after one
    success, and a key or endpoint edited since would still validate.
    """
    return f"probe-{uuid.uuid4().hex}"


def _failed(cause: str, error: str | None = None) -> ValidationResult:
    return ValidationResult(success=False, message=f"Validation failed: {cause}", error=error)


def _http_status(exc: Exception) -> int | None:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code
    status = getattr(exc, "status_code", None)  # the transport's LLMHTTPError carries the provider's status
    return status if isinstance(status, int) else None


def _explain(exc: Exception) -> str:
    """Name what a refused probe means for the settings form; the classifier misses a bare 404 and httpx transport errors.

    A failure with no cause of its own here is shown in the provider's words (what to change is in them), else by the
    status the provider answered, else by the text of the failure.
    """
    reason = classify_failover_reason(exc)
    if _http_status(exc) == 404:
        reason = FailoverReason.MODEL_NOT_FOUND
    elif isinstance(exc, httpx.TransportError):
        reason = FailoverReason.TIMEOUT
    cause = _CAUSES.get(reason)
    if cause is not None:
        return cause
    said = provider_message(exc)
    if said:
        return said
    status = _http_status(exc)
    return error_text(exc) if status is None else f"the provider answered HTTP {status}"


def _without_key(text: str, api_key: str) -> str:
    """Hide a key a provider repeats in its answer; a blank key has nothing to hide and would match every gap between words."""
    return text.replace(api_key, "***") if api_key.strip() else text


def _refused(request: RetrievalProbeRequest, exc: Exception) -> ValidationResult:
    # Providers may repeat the key in an error body or sentence: it must travel back in neither the message nor the error.
    cause = _without_key(_explain(exc), request.api_key)
    logger.warning("Embedding validation failed for model %s: %s (%s)", request.model, cause, type(exc).__name__)
    return _failed(cause, _without_key(str(exc), request.api_key))


@router.post("/embedding", response_model=ValidationResult, summary="Validate embedding configuration")
async def validate_embedding(request: RetrievalProbeRequest) -> ValidationResult:
    """Embed one short text through the configured provider."""
    if not request.api_key:
        return _failed("an API key is required")
    service = get_embedding_service(EmbeddingConfig(model=request.model, api_key=request.api_key, api_base=request.api_base))
    try:
        vector = await service.embed(_probe_text())
    except Exception as exc:
        return _refused(request, exc)
    if not vector:
        return _failed("the provider returned no embedding")
    return ValidationResult(success=True, message=f"Validation successful (dimension: {len(vector)})")
