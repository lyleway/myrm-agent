"""[INPUT]
- myrm_agent_harness.core.security.http.secure_fetch::secure_request (POS: SSRF-guarded HTTP fetch)
- myrm_agent_harness.toolkits.llms.transport::endpoint_of (POS: the one grammar for a pasted endpoint address)
- myrm_agent_harness.utils.url_utils::CLOUD_METADATA_ADDRESSES (POS: the one definition of the cloud metadata endpoints)
- myrm_agent_harness.infra.tls_compat::create_httpx_client (POS: TLS-compatible httpx client)
- myrm_agent_harness.api.hooks::vercel_headers (POS: the header set Vercel AI Gateway documents for app attribution)
- app.config.deploy_mode::is_local_mode (POS: local/desktop deploy mode)
- app.core.brand::CLIENT_ATTRIBUTION (POS: the application identity announced to model gateways)
- app.api.integrations.ollama::OllamaShowMetadata, probe_ollama_models_metadata (POS: bounded Ollama /api/show metadata probe)
- .discovery_metadata::DiscoveredModelMetadata, extract_models_metadata (POS: verified OpenAI /v1/models metadata extractor)

[OUTPUT]
- discover_models: probe an OpenAI-compatible endpoint (and bounded Ollama `/api/show` when explicitly Ollama) and return model IDs plus optional verified `model_metadata`
- ModelDiscoveryRequest / ModelDiscoveryResult
- _normalize_api_base, _build_models_candidates, _extract_model_ids, _is_loopback_host,
  _is_trusted_split_stack_host

[POS]
Model discovery endpoint. Derives candidate endpoints from whatever URL the user pasted (read by the same grammar
the chat call uses, so a probe and a call reach the same root) and decides which hosts local/desktop deployments
may probe without a key, while blocking cloud metadata. A scheme-less address is refused rather than guessed as
``http://``: the probe sends the key, and a guess would send it unencrypted to a remote host.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import math
from urllib.parse import urlparse, urlunparse

import httpx
from fastapi.responses import JSONResponse
from myrm_agent_harness.api.hooks import vercel_headers
from myrm_agent_harness.core.security.guards.ssrf import SSRFSecurityError
from myrm_agent_harness.core.security.http.secure_fetch import secure_request
from myrm_agent_harness.infra.tls_compat import create_httpx_client
from myrm_agent_harness.toolkits.llms.transport import Endpoint, ProviderProfile, endpoint_of
from myrm_agent_harness.utils.url_utils import CLOUD_METADATA_ADDRESSES
from pydantic import BaseModel, Field

from app.api.integrations.ollama import OllamaShowMetadata, probe_ollama_models_metadata
from app.config.deploy_mode import is_local_mode
from app.core.brand import CLIENT_ATTRIBUTION
from app.core.utils.response_utils import success_response
from app.schemas.responses import StandardSuccessResponse

from .common import _LOCAL_NO_AUTH_KEY_MARKER, router
from .discovery_metadata import DiscoveredModelMetadata, extract_models_metadata
from .llamacpp_probe import probe_llamacpp_props

_MODELS_DISCOVERY_TIMEOUT_S = 8.0
_MIN_DISCOVERY_TIMEOUT_S = 3.0
_MAX_DISCOVERY_TIMEOUT_S = 60.0
_MAX_DISCOVERY_RESPONSE_BYTES = 4 * 1024 * 1024  # 4 MiB body guard
_MAX_OLLAMA_METADATA_PROBES = 8


def _resolve_discovery_timeout_s(raw_timeout: float | None) -> float:
    """Resolve effective discovery wall-clock budget in seconds, clamped to ``[3.0, 60.0]``."""
    if raw_timeout is None or isinstance(raw_timeout, bool) or not math.isfinite(raw_timeout):
        return _MODELS_DISCOVERY_TIMEOUT_S
    return min(max(float(raw_timeout), _MIN_DISCOVERY_TIMEOUT_S), _MAX_DISCOVERY_TIMEOUT_S)


_OPENAI_COMPATIBLE = ProviderProfile(id="openai_compatible")


def _normalize_api_base(raw_url: str) -> Endpoint:
    """The root and query of the pasted address; raises ValueError when it is empty or not an http(s) URL."""
    endpoint = endpoint_of(_OPENAI_COMPATIBLE, raw_url)
    if endpoint is None:
        raise ValueError("API URL is required")
    return endpoint


def _build_models_candidates(base_url: str) -> list[str]:
    base = base_url.rstrip("/")
    parsed = urlparse(base)
    path = parsed.path.rstrip("/")
    candidates: list[str] = []

    if path.endswith("/models"):
        candidates.append(base)

    if path:
        parts = [p for p in path.split("/") if p]
        if parts:
            parent1 = "/" + "/".join(parts[:-1]) if len(parts) > 1 else ""
            parent2 = "/" + "/".join(parts[:-2]) if len(parts) > 2 else ""
            candidates.append(urlunparse(parsed._replace(path=(parent1 + "/models") if parent1 else "/models")))
            if parent2:
                candidates.append(urlunparse(parsed._replace(path=f"{parent2}/models")))

    if not path:
        candidates.append(urlunparse(parsed._replace(path="/v1/models")))
        candidates.append(urlunparse(parsed._replace(path="/api/v1/models")))
        candidates.append(urlunparse(parsed._replace(path="/api/models")))

    candidates.append(urlunparse(parsed._replace(path=f"{path}/models" if path else "/models")))
    deduped = list(dict.fromkeys(candidates))
    return [url.rstrip("/") for url in deduped]


def _extract_model_ids(payload: object) -> list[str]:
    if isinstance(payload, dict):
        raw_data = payload.get("data")
        if isinstance(raw_data, list):
            return [
                str(item.get("id") or item.get("key"))
                for item in raw_data
                if isinstance(item, dict) and (item.get("id") or item.get("key"))
            ]
        raw_models = payload.get("models")
        if isinstance(raw_models, list):
            return [
                str(item.get("id") or item.get("key"))
                for item in raw_models
                if isinstance(item, dict) and (item.get("id") or item.get("key"))
            ]
    if isinstance(payload, list):
        return [
            str(item.get("id") or item.get("key"))
            for item in payload
            if isinstance(item, dict) and (item.get("id") or item.get("key"))
        ]
    return []


def _is_loopback_host(hostname: str | None) -> bool:
    if not hostname:
        return False
    lowered = hostname.lower().strip("[]")
    if lowered == "localhost":
        return True
    try:
        parsed_ip = ipaddress.ip_address(lowered)
    except ValueError:
        return False
    return parsed_ip.is_loopback or parsed_ip.is_unspecified


def _is_trusted_split_stack_host(hostname: str | None) -> bool:
    """Check if a hostname represents a loopback, RFC1918 private LAN, Tailscale CGNAT, or .local mDNS host.

    Excludes 169.254.0.0/16 and every named cloud metadata endpoint to prevent SSRF credential theft. Two of those
    lie in the private and CGNAT ranges; the SSRF guard refuses them even for a granted host, so a key-free probe
    of one could only fail.
    """
    if not hostname:
        return False
    lowered = hostname.lower().strip("[]")
    if lowered == "localhost" or lowered.endswith(".local"):
        return True

    try:
        parsed_ip = ipaddress.ip_address(lowered)
    except ValueError:
        return False

    v4 = parsed_ip.ipv4_mapped if isinstance(parsed_ip, ipaddress.IPv6Address) else parsed_ip
    ip_to_check = v4 or parsed_ip

    # Explicitly block link-local cloud metadata endpoints (e.g. 169.254.169.254)
    if ip_to_check.is_link_local or (isinstance(ip_to_check, ipaddress.IPv4Address) and ip_to_check in _LINK_LOCAL_IPV4_NETWORK):
        return False

    if ip_to_check in CLOUD_METADATA_ADDRESSES:
        return False

    if ip_to_check.is_loopback or ip_to_check.is_unspecified:
        return True

    if ip_to_check.is_private:
        return True

    if isinstance(ip_to_check, ipaddress.IPv4Address) and ip_to_check in _TAILSCALE_CGNAT_NETWORK:
        return True

    return False


_TAILSCALE_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")
_LINK_LOCAL_IPV4_NETWORK = ipaddress.ip_network("169.254.0.0/16")


class ModelDiscoveryRequest(BaseModel):
    api_url: str = Field(..., min_length=1, description="OpenAI-compatible API base URL or endpoint URL")
    api_key: str | None = Field(default=None, description="Optional API key (required for non-local endpoints)")
    provider_id: str | None = Field(
        default=None,
        description="Optional provider id (e.g. 'ollama' enables bounded /api/show metadata probes on trusted local hosts)",
    )
    probe_models: list[str] | None = Field(
        default=None,
        description="Optional bounded model subset to prioritize during Ollama /api/show probing",
    )
    timeout_seconds: float | None = Field(
        default=None,
        description="Optional overall wall-clock discovery timeout in seconds (defaults to 8s, clamped to [3, 60])",
    )


class ModelDiscoveryResult(BaseModel):
    success: bool = Field(..., description="Whether model discovery succeeded")
    normalized_api_url: str = Field(..., description="Normalized API base URL")
    models_url: str | None = Field(default=None, description="Resolved models endpoint URL")
    models: list[str] = Field(default_factory=list, description="Discovered model IDs")
    model_metadata: dict[str, DiscoveredModelMetadata] = Field(
        default_factory=dict,
        description="Optional verified per-model token limits and modalities observed from the endpoint",
    )
    no_auth_local: bool = Field(default=False, description="Whether no-auth local policy was used")
    error: str | None = Field(default=None, description="Error message when discovery fails")


async def _read_bounded_response(response: httpx.Response, *, max_bytes: int = _MAX_DISCOVERY_RESPONSE_BYTES) -> bytes:
    """Read an HTTP response body enforcing ``max_bytes`` ceiling before JSON decoding."""
    content_length = response.headers.get("content-length")
    if content_length and content_length.strip().isdigit() and int(content_length.strip()) > max_bytes:
        raise ValueError(f"Discovery response exceeds {max_bytes} bytes limit")
    chunks = bytearray()
    async for chunk in response.aiter_bytes():
        chunks.extend(chunk)
        if len(chunks) > max_bytes:
            raise ValueError(f"Discovery response exceeds {max_bytes} bytes limit")
    return bytes(chunks)


def _merge_ollama_metadata(
    existing: dict[str, DiscoveredModelMetadata],
    ollama_probed: dict[str, OllamaShowMetadata],
) -> dict[str, DiscoveredModelMetadata]:
    merged = dict(existing)
    for model_name, raw_meta in ollama_probed.items():
        prev = merged.get(model_name)
        merged[model_name] = DiscoveredModelMetadata(
            source="ollama_show",
            total_context_tokens=prev.total_context_tokens if prev else None,
            max_input_tokens=raw_meta.runtime_context_tokens
            if raw_meta.runtime_context_tokens is not None
            else (prev.max_input_tokens if prev else None),
            max_output_tokens=prev.max_output_tokens if prev else None,
            theoretical_context_tokens=raw_meta.theoretical_context_tokens
            if raw_meta.theoretical_context_tokens is not None
            else (prev.theoretical_context_tokens if prev else None),
            is_hard_limit=raw_meta.runtime_context_tokens is not None
            or (prev.is_hard_limit if prev else False),
            input_modalities=prev.input_modalities if prev else None,
            supports_vision=raw_meta.supports_vision
            if raw_meta.supports_vision is not None
            else (prev.supports_vision if prev else None),
            supports_function_calling=raw_meta.supports_function_calling
            if raw_meta.supports_function_calling is not None
            else (prev.supports_function_calling if prev else None),
            supports_reasoning=raw_meta.supports_reasoning
            if raw_meta.supports_reasoning is not None
            else (prev.supports_reasoning if prev else None),
            supports_audio_input=prev.supports_audio_input if prev else None,
            supports_video_input=prev.supports_video_input if prev else None,
        )
    return merged


def _merge_llamacpp_metadata(
    existing: dict[str, DiscoveredModelMetadata],
    llamacpp_ctx: dict[str, int],
) -> dict[str, DiscoveredModelMetadata]:
    merged = dict(existing)
    for model_name, n_ctx in llamacpp_ctx.items():
        prev = merged.get(model_name)
        if prev is not None and prev.is_hard_limit:
            continue
        merged[model_name] = DiscoveredModelMetadata(
            source="llamacpp_props",
            total_context_tokens=n_ctx,
            max_input_tokens=n_ctx,
            max_output_tokens=prev.max_output_tokens if prev else None,
            theoretical_context_tokens=prev.theoretical_context_tokens if prev else None,
            is_hard_limit=True,
            input_modalities=prev.input_modalities if prev else None,
            supports_vision=prev.supports_vision if prev else None,
            supports_function_calling=prev.supports_function_calling if prev else None,
            supports_reasoning=prev.supports_reasoning if prev else None,
            supports_audio_input=prev.supports_audio_input if prev else None,
            supports_video_input=prev.supports_video_input if prev else None,
        )
    return merged


@router.post("/discover-models", response_model=StandardSuccessResponse)
async def discover_models(request: ModelDiscoveryRequest) -> JSONResponse:
    """Discover model IDs from an OpenAI-compatible endpoint.

    Uses server-side SSRF-guarded probing to avoid exposing the frontend
    proxy to arbitrary URL fetches. Supports no-auth local endpoints in
    local/tauri deploy mode only.
    """

    try:
        endpoint = _normalize_api_base(request.api_url)
    except ValueError as exc:
        result = ModelDiscoveryResult(
            success=False,
            normalized_api_url=request.api_url.strip(),
            error=str(exc),
        )
        return success_response(data=result.model_dump())

    normalized_api_url = endpoint.root
    parsed = urlparse(normalized_api_url)
    is_split_stack = _is_trusted_split_stack_host(parsed.hostname)
    api_key = (request.api_key or "").strip()
    use_no_auth_local = False
    if not api_key:
        if is_split_stack and is_local_mode():
            use_no_auth_local = True
            api_key = _LOCAL_NO_AUTH_KEY_MARKER
        else:
            result = ModelDiscoveryResult(
                success=False,
                normalized_api_url=normalized_api_url,
                error="API key is required for non-local endpoints",
            )
            return success_response(data=result.model_dump())

    headers: dict[str, str] = {
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if not use_no_auth_local:
        headers["Authorization"] = f"Bearer {api_key}"
    if parsed.hostname and "ai-gateway.vercel.sh" in parsed.hostname.lower():
        headers.update(vercel_headers(CLIENT_ATTRIBUTION))

    candidates = _build_models_candidates(normalized_api_url)
    last_error: str | None = None
    hostname = parsed.hostname
    allowed_hosts = [hostname] if hostname and is_split_stack and is_local_mode() else None
    effective_timeout_s = _resolve_discovery_timeout_s(request.timeout_seconds)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + effective_timeout_s

    try:
        async with (
            asyncio.timeout(effective_timeout_s),
            create_httpx_client(timeout=effective_timeout_s, follow_redirects=False) as client,
        ):
            for models_url in candidates:
                remaining_s = deadline - loop.time()
                if remaining_s <= 0:
                    raise TimeoutError
                response: httpx.Response | None = None
                try:
                    response = await secure_request(
                        client,
                        "GET",
                        models_url,
                        headers=headers,
                        params=dict(endpoint.query) or None,
                        timeout=remaining_s,
                        allowed_internal_hosts=allowed_hosts,
                    )
                    raw_bytes = await _read_bounded_response(response)
                    text_payload = raw_bytes.decode("utf-8", errors="replace")
                    if response.status_code >= 400:
                        last_error = f"Provider returned {response.status_code}: {text_payload[:200]}"
                        continue

                    payload = json.loads(text_payload)
                    model_ids = _extract_model_ids(payload)
                    model_metadata = extract_models_metadata(payload)

                    if (
                        (request.provider_id or "").strip().lower() == "ollama"
                        and is_split_stack
                        and is_local_mode()
                        and model_ids
                    ):
                        probe_targets = (
                            [m for m in request.probe_models if m in model_ids]
                            if request.probe_models
                            else model_ids
                        )
                        ollama_probed = await probe_ollama_models_metadata(
                            client,
                            normalized_api_url,
                            probe_targets or model_ids,
                            max_probes=_MAX_OLLAMA_METADATA_PROBES,
                        )
                        if ollama_probed:
                            model_metadata = _merge_ollama_metadata(model_metadata, ollama_probed)
                    elif is_split_stack and is_local_mode() and model_ids:
                        unconfirmed_models = [
                            m
                            for m in (request.probe_models or model_ids)
                            if m in model_ids and not (model_metadata.get(m) and model_metadata[m].is_hard_limit)
                        ]
                        if unconfirmed_models:
                            probe_remaining = max(0.5, min(3.0, deadline - loop.time()))
                            llamacpp_probed = await probe_llamacpp_props(
                                client,
                                normalized_api_url,
                                unconfirmed_models,
                                headers=headers,
                                allowed_internal_hosts=allowed_hosts,
                                timeout_s=probe_remaining,
                            )
                            if llamacpp_probed:
                                model_metadata = _merge_llamacpp_metadata(model_metadata, llamacpp_probed)

                    result = ModelDiscoveryResult(
                        success=True,
                        normalized_api_url=normalized_api_url,
                        models_url=models_url,
                        models=model_ids,
                        model_metadata=model_metadata,
                        no_auth_local=use_no_auth_local,
                    )
                    return success_response(data=result.model_dump())
                except SSRFSecurityError as exc:
                    result = ModelDiscoveryResult(
                        success=False,
                        normalized_api_url=normalized_api_url,
                        error=f"SSRF blocked: {exc}",
                    )
                    return success_response(data=result.model_dump())
                except TimeoutError:
                    raise
                except json.JSONDecodeError:
                    last_error = f"Provider returned invalid JSON from {models_url}"
                except Exception as exc:
                    last_error = f"{type(exc).__name__}: {exc}"
                finally:
                    if response is not None:
                        await response.aclose()
    except TimeoutError:
        last_error = f"Model discovery timed out after {effective_timeout_s:.1f}s"

    result = ModelDiscoveryResult(
        success=False,
        normalized_api_url=normalized_api_url,
        error=last_error or "Unable to discover models from endpoint",
    )
    return success_response(data=result.model_dump())
