"""Core TTS generation engine.

[INPUT]
- httpx (POS: Async HTTP client)
- models::TTSConfig, TTSResult, TTSGenerationError, MediaMeta (POS: Data models)
- _media_shared.upstream_failures::is_gateway_failure (POS: whether a failed call through the gateway billed nothing,
  so the request may go over the user's own key)

[OUTPUT]
- AsyncTTSEngine: Core TTS generation engine

[POS]
Handles HTTP requests to TTS providers (ElevenLabs, Volcengine
Doubao-TTS / Seed-Audio). A gateway call that billed nothing (the request never
left the client, or the gateway answered 402 or 5xx) repeats the same request
directly over the user's own key without spending a retry; a read timeout does
not, since the gateway may already have billed the call. Volcengine OpenSpeech
endpoints are not proxied by the gateway and always connect directly via
tts/volcengine.py.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import replace

from myrm_agent_harness.infra.tls_compat import create_httpx_client
from myrm_agent_harness.toolkits.llms._media_shared.upstream_failures import is_gateway_failure

from .models import (
    SUPPORTED_TTS_PROVIDERS,
    MediaMeta,
    TTSConfig,
    TTSGenerationError,
    TTSResult,
)

logger = logging.getLogger(__name__)

# Providers reachable through the gateway and also directly with the user's own key; Volcengine is direct-only.
_GATEWAY_BYPASS_PROVIDERS = SUPPORTED_TTS_PROVIDERS - {"volcengine"}


class AsyncTTSEngine:
    """Async TTS generation engine."""

    def __init__(self, config: TTSConfig) -> None:
        self.config = config

    async def generate(self, text: str, *, style: str | None = None) -> TTSResult:
        """Generate speech from text with an optional speaking style directive."""
        bypass_gateway = False
        last_error: Exception | None = None
        start_time = time.time()
        calls = 0
        attempt = 0

        while attempt <= self.config.max_retries:
            calls += 1
            try:
                result = await self._call_provider(text, bypass_gateway=bypass_gateway, style=style)
            except Exception as e:
                last_error = e

                if not bypass_gateway and self._can_bypass_gateway() and is_gateway_failure(e):
                    logger.warning(
                        "Gateway TTS failed (%s: %s), falling back to direct provider API (BYOK)",
                        type(e).__name__,
                        e,
                    )
                    bypass_gateway = True
                    continue  # the same attempt again over the direct connection: bypassing costs no retry

                if attempt < self.config.max_retries:
                    await asyncio.sleep(1.0 * (2**attempt))
                attempt += 1
            else:
                # Outside the try: a storage failure is not a provider failure, so it is never retried.
                return await self._persist(result, text)

        latency_ms = (time.time() - start_time) * 1000
        # A real httpx timeout carries no text, so the type name is what tells the caller what failed.
        error = f"{type(last_error).__name__}: {last_error}" if str(last_error) else type(last_error).__name__
        raise TTSGenerationError(
            f"TTS generation failed after {calls} attempts. Last error: {error}",
            latency_ms=latency_ms,
        )

    def _can_bypass_gateway(self) -> bool:
        """Whether the user's own key can take over from the gateway: a direct route for the provider and a key."""
        gateway = self.config.gateway_config
        return bool(
            self.config.provider in _GATEWAY_BYPASS_PROVIDERS
            and gateway
            and gateway.use_gateway
            and self.config.api_key
        )

    async def _call_provider(
        self,
        text: str,
        bypass_gateway: bool,
        style: str | None = None,
    ) -> TTSResult:
        start_time = time.time()
        provider = self.config.provider

        if provider == "volcengine":
            # The unified gateway does not proxy Volcengine OpenSpeech
            # endpoints; always connect directly with the Volcengine protocol.
            from .volcengine import (
                build_volcengine_request,
                parse_volcengine_response,
                resolve_volcengine_timeout,
            )

            request = build_volcengine_request(self.config, text, style)
            async with create_httpx_client(timeout=resolve_volcengine_timeout(self.config)) as client:
                response = await client.post(request.url, headers=request.headers, json=request.payload)
                response.raise_for_status()
                audio_bytes, mime_type, duration_seconds = await parse_volcengine_response(
                    request, response, self.config
                )
        else:
            url, headers, payload = self._build_request(text, bypass_gateway)

            async with create_httpx_client(timeout=self.config.timeout_seconds) as client:
                response = await client.post(url, headers=headers, json=payload)
                response.raise_for_status()
                audio_bytes = response.content
                mime_type = response.headers.get("content-type", "audio/mpeg")
                duration_seconds = None

        latency_ms = (time.time() - start_time) * 1000

        return TTSResult(
            audio_bytes=audio_bytes,
            mime_type=mime_type,
            provider=provider,
            model=self.config.model,
            latency_ms=latency_ms,
            duration_seconds=duration_seconds,
        )

    async def _persist(self, result: TTSResult, text: str) -> TTSResult:
        """Store the audio through the media callback and attach its stable reference.

        Fail-closed: with a callback configured, audio that cannot be stored (callback error, empty reference) is a
        failed generation. Without one the result is returned as the provider gave it.
        """
        callback = self.config.media_callback
        if callback is None:
            return result
        try:
            reference = await callback(
                result.audio_bytes,
                result.mime_type,
                MediaMeta(prompt=text, model=result.model, provider=result.provider),
            )
            if not reference:
                raise ValueError("the media callback returned an empty reference")
        except Exception as exc:
            raise TTSGenerationError(
                f"Failed to store the generated audio: {exc}", latency_ms=result.latency_ms
            ) from exc
        return replace(result, persisted_ref=reference)

    def _build_request(self, text: str, bypass_gateway: bool) -> tuple[str, dict[str, str], dict[str, object]]:
        provider = self.config.provider

        if not bypass_gateway and self.config.gateway_config and self.config.gateway_config.use_gateway:
            base_url = (self.config.gateway_config.gateway_url or "").rstrip("/")
            if provider == "elevenlabs":
                url = f"{base_url}/tts/elevenlabs/{self.config.voice}"
            else:
                url = f"{base_url}/tts/{provider}/{self.config.model}"

            headers = {
                "Authorization": f"Bearer {self.config.gateway_config.auth_token}",
                "Content-Type": "application/json",
            }
        else:
            api_key = self.config.api_key.get_secret_value() if self.config.api_key else ""
            if provider == "elevenlabs":
                url = self.config.base_url or f"https://api.elevenlabs.io/v1/text-to-speech/{self.config.voice}"
                headers = {
                    "xi-api-key": api_key,
                    "Content-Type": "application/json",
                }
            else:
                raise ValueError(f"Unsupported TTS provider: {provider}")

        payload: dict[str, object]
        if provider == "elevenlabs":
            payload = {
                "model_id": self.config.model,
                "text": text,
            }
        else:
            payload = {"text": text}

        return url, headers, payload
