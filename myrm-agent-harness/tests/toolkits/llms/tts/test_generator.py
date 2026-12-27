"""Unit tests for AsyncTTSEngine."""

from __future__ import annotations

from contextlib import AbstractContextManager
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from pydantic import SecretStr

from myrm_agent_harness.core.config.gateway import ToolGatewayConfig
from myrm_agent_harness.toolkits.llms.tts.generator import AsyncTTSEngine
from myrm_agent_harness.toolkits.llms.tts.models import TTSConfig, TTSGenerationError, TTSResult


def _config(provider: str = "elevenlabs", **overrides: object) -> TTSConfig:
    fields: dict[str, object] = {"provider": provider, "model": "eleven_v2", "voice": "voice-1"}
    fields.update(overrides)
    return TTSConfig.model_validate(fields)


@pytest.fixture
def gateway_config() -> ToolGatewayConfig:
    return ToolGatewayConfig(
        use_gateway=True,
        gateway_url="https://gateway.example/tool-relay",
        auth_token="gateway-token",
    )


def _mock_http_response(*, content: bytes = b"audio-bytes", content_type: str = "audio/mpeg") -> MagicMock:
    response = MagicMock()
    response.content = content
    response.headers = {"content-type": content_type}
    response.raise_for_status = MagicMock()
    return response


def _patch_async_client(
    post_return: MagicMock | Exception,
) -> tuple[AsyncMock, AbstractContextManager[MagicMock | AsyncMock]]:
    mock_client = AsyncMock()
    if isinstance(post_return, Exception):
        mock_client.post = AsyncMock(side_effect=post_return)
    else:
        mock_client.post = AsyncMock(return_value=post_return)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    return mock_client, patch(
        "myrm_agent_harness.toolkits.llms.tts.generator.create_httpx_client",
        return_value=mock_client,
    )


def test_build_request_elevenlabs_direct() -> None:
    engine = AsyncTTSEngine(
        _config("elevenlabs", api_key=SecretStr("el-key"), voice="voice-123", model="eleven_v2"),
    )
    url, headers, body = engine._build_request("hi", bypass_gateway=True)

    assert url == "https://api.elevenlabs.io/v1/text-to-speech/voice-123"
    assert headers["xi-api-key"] == "el-key"
    assert body == {"model_id": "eleven_v2", "text": "hi"}


def test_build_request_elevenlabs_gateway(gateway_config: ToolGatewayConfig) -> None:
    engine = AsyncTTSEngine(
        _config("elevenlabs", voice="v1", gateway_config=gateway_config),
    )
    url, headers, _ = engine._build_request("hello", bypass_gateway=False)
    assert url == "https://gateway.example/tool-relay/tts/elevenlabs/v1"
    assert headers["Authorization"] == "Bearer gateway-token"


def test_build_request_gateway_generic_provider(gateway_config: ToolGatewayConfig) -> None:
    engine = AsyncTTSEngine(
        _config("fish_audio", model="s1", gateway_config=gateway_config),
    )
    url, _, body = engine._build_request("hello", bypass_gateway=False)
    assert url == "https://gateway.example/tool-relay/tts/fish_audio/s1"
    assert body == {"text": "hello"}


@pytest.mark.parametrize("provider", ["unknown", "openai"])
def test_build_request_unsupported_provider_direct(provider: str) -> None:
    engine = AsyncTTSEngine(_config(provider, api_key=SecretStr("k")))
    with pytest.raises(ValueError, match="Unsupported TTS provider"):
        engine._build_request("hello", bypass_gateway=True)


@pytest.mark.asyncio
async def test_generate_success() -> None:
    engine = AsyncTTSEngine(_config(api_key=SecretStr("el-key")))
    mock_client, client_patch = _patch_async_client(_mock_http_response())

    with client_patch:
        result = await engine.generate("hello")

    assert result.audio_bytes == b"audio-bytes"
    assert result.mime_type == "audio/mpeg"
    assert result.provider == "elevenlabs"
    mock_client.post.assert_awaited_once()


@pytest.mark.asyncio
async def test_generate_attaches_the_reference_the_media_callback_returns() -> None:
    callback = AsyncMock(return_value="media://aud1")
    engine = AsyncTTSEngine(_config(api_key=SecretStr("sk-test"), media_callback=callback))
    _, client_patch = _patch_async_client(_mock_http_response())

    with client_patch:
        result = await engine.generate("persist me")

    assert result.persisted_ref == "media://aud1"
    callback.assert_awaited_once()
    call = callback.await_args
    assert call is not None
    args = call.args
    assert args[0] == b"audio-bytes"
    assert args[1] == "audio/mpeg"
    assert args[2].prompt == "persist me"


@pytest.mark.asyncio
async def test_generate_without_a_callback_has_no_reference() -> None:
    engine = AsyncTTSEngine(_config(api_key=SecretStr("sk-test")))
    _, client_patch = _patch_async_client(_mock_http_response())

    with client_patch:
        result = await engine.generate("hello")

    assert result.persisted_ref is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "callback",
    [AsyncMock(side_effect=RuntimeError("storage down")), AsyncMock(return_value="")],
    ids=["callback-raises", "empty-reference"],
)
async def test_audio_that_cannot_be_stored_fails_without_calling_the_provider_again(callback: AsyncMock) -> None:
    engine = AsyncTTSEngine(_config(api_key=SecretStr("sk-test"), max_retries=2, media_callback=callback))
    mock_client, client_patch = _patch_async_client(_mock_http_response())

    with client_patch, pytest.raises(TTSGenerationError, match="Failed to store the generated audio"):
        await engine.generate("hello")

    mock_client.post.assert_awaited_once()
    assert callback.await_count == 1


@pytest.mark.asyncio
async def test_generate_gateway_failover_to_byok(gateway_config: ToolGatewayConfig) -> None:
    engine = AsyncTTSEngine(
        _config(
            api_key=SecretStr("sk-byok"),
            gateway_config=gateway_config,
            max_retries=1,
        ),
    )
    success = _mock_http_response(content=b"direct-audio")
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(
        side_effect=[
            httpx.HTTPStatusError(
                "502 Bad Gateway",
                request=MagicMock(),
                response=MagicMock(status_code=502, text="502"),
            ),
            success,
        ],
    )
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)

    with patch("myrm_agent_harness.toolkits.llms.tts.generator.create_httpx_client", return_value=mock_client):
        result = await engine.generate("failover")

    assert result.audio_bytes == b"direct-audio"
    assert mock_client.post.await_count == 2


_SLEEP = "myrm_agent_harness.toolkits.llms.tts.generator.asyncio.sleep"


def _gateway_answer(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://gateway.example/tool-relay/tts/elevenlabs/voice-1")
    return httpx.HTTPStatusError(
        "the gateway answered", request=request, response=httpx.Response(status, request=request)
    )


def _audio() -> TTSResult:
    return TTSResult(audio_bytes=b"direct-audio", mime_type="audio/mpeg", provider="elevenlabs", model="eleven_v2")


def _bypass_flags(call_provider: AsyncMock) -> list[bool]:
    """For each provider call, whether it went over the user's own key instead of the gateway."""
    return [call.kwargs["bypass_gateway"] for call in call_provider.await_args_list]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        _gateway_answer(500),
        _gateway_answer(502),
        _gateway_answer(503),
        _gateway_answer(504),
        _gateway_answer(402),
        httpx.ConnectError("refused"),
        httpx.ConnectTimeout(""),
    ],
    ids=[
        "internal-error",
        "bad-gateway",
        "unavailable",
        "gateway-timeout",
        "out-of-balance",
        "connect-error",
        "connect-timeout",
    ],
)
async def test_a_gateway_failure_repeats_the_request_over_the_own_key_without_spending_a_retry(
    failure: Exception, gateway_config: ToolGatewayConfig
) -> None:
    engine = AsyncTTSEngine(_config(api_key=SecretStr("sk-own"), gateway_config=gateway_config, max_retries=0))
    call_provider = AsyncMock(side_effect=[failure, _audio()])

    with patch.object(engine, "_call_provider", call_provider):
        result = await engine.generate("hello")

    assert result.audio_bytes == b"direct-audio"
    assert _bypass_flags(call_provider) == [False, True]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [httpx.ReadTimeout(""), TimeoutError()], ids=["read-timeout", "builtin-timeout"])
async def test_a_gateway_timeout_is_never_repeated_over_the_own_key(
    failure: Exception, gateway_config: ToolGatewayConfig
) -> None:
    """The gateway may still bill a call the client gave up on, so the own key must not repeat it."""
    engine = AsyncTTSEngine(_config(api_key=SecretStr("sk-own"), gateway_config=gateway_config, max_retries=0))
    call_provider = AsyncMock(side_effect=[failure, _audio()])

    with patch.object(engine, "_call_provider", call_provider), pytest.raises(TTSGenerationError):
        await engine.generate("hello")

    assert _bypass_flags(call_provider) == [False]


@pytest.mark.asyncio
async def test_a_gateway_failure_on_a_later_attempt_still_reaches_the_own_key(
    gateway_config: ToolGatewayConfig,
) -> None:
    engine = AsyncTTSEngine(_config(api_key=SecretStr("sk-own"), gateway_config=gateway_config, max_retries=1))
    call_provider = AsyncMock(side_effect=[RuntimeError("connection reset"), httpx.ConnectTimeout(""), _audio()])

    with patch.object(engine, "_call_provider", call_provider), patch(_SLEEP, new_callable=AsyncMock) as sleep:
        result = await engine.generate("hello")

    assert result.audio_bytes == b"direct-audio"
    assert _bypass_flags(call_provider) == [False, False, True]
    sleep.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 401, 403, 404, 429])
async def test_a_4xx_answer_other_than_402_stays_on_the_gateway(status: int, gateway_config: ToolGatewayConfig) -> None:
    engine = AsyncTTSEngine(_config(api_key=SecretStr("sk-own"), gateway_config=gateway_config, max_retries=0))
    call_provider = AsyncMock(side_effect=_gateway_answer(status))

    with patch.object(engine, "_call_provider", call_provider), pytest.raises(TTSGenerationError):
        await engine.generate("hello")

    assert _bypass_flags(call_provider) == [False]


@pytest.mark.asyncio
async def test_without_an_own_key_a_gateway_failure_is_reported_as_it_is(gateway_config: ToolGatewayConfig) -> None:
    engine = AsyncTTSEngine(_config(gateway_config=gateway_config, max_retries=1))
    call_provider = AsyncMock(side_effect=httpx.ReadTimeout(""))

    with (
        patch.object(engine, "_call_provider", call_provider),
        patch(_SLEEP, new_callable=AsyncMock),
        pytest.raises(TTSGenerationError, match=r"after 2 attempts.*ReadTimeout"),
    ):
        await engine.generate("hello")

    assert _bypass_flags(call_provider) == [False, False]


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["volcengine", "fish_audio"])
async def test_a_provider_without_a_gateway_route_and_a_direct_route_is_never_bypassed(
    provider: str, gateway_config: ToolGatewayConfig
) -> None:
    """Volcengine always connects directly; any other id works only through the gateway."""
    engine = AsyncTTSEngine(
        _config(provider, api_key=SecretStr("sk-own"), gateway_config=gateway_config, max_retries=0)
    )
    call_provider = AsyncMock(side_effect=httpx.ReadTimeout(""))

    with patch.object(engine, "_call_provider", call_provider), pytest.raises(TTSGenerationError, match="ReadTimeout"):
        await engine.generate("hello")

    assert _bypass_flags(call_provider) == [False]


@pytest.mark.asyncio
async def test_a_failed_bypass_is_reported_with_the_real_number_of_attempts(gateway_config: ToolGatewayConfig) -> None:
    engine = AsyncTTSEngine(_config(api_key=SecretStr("sk-own"), gateway_config=gateway_config, max_retries=0))
    call_provider = AsyncMock(side_effect=[_gateway_answer(502), _gateway_answer(500)])

    with (
        patch.object(engine, "_call_provider", call_provider),
        pytest.raises(TTSGenerationError, match=r"after 2 attempts. Last error: HTTPStatusError: the gateway answered"),
    ):
        await engine.generate("hello")

    assert _bypass_flags(call_provider) == [False, True]


@pytest.mark.asyncio
async def test_generate_retries_then_raises() -> None:
    engine = AsyncTTSEngine(
        _config(api_key=SecretStr("sk-test"), max_retries=1),
    )
    _, client_patch = _patch_async_client(RuntimeError("network down"))

    with (
        client_patch,
        patch("myrm_agent_harness.toolkits.llms.tts.generator.asyncio.sleep", new_callable=AsyncMock),
        pytest.raises(TTSGenerationError, match="network down"),
    ):
        await engine.generate("retry")


@pytest.mark.asyncio
async def test_unsupported_provider_raises_generation_error() -> None:
    engine = AsyncTTSEngine(_config("unknown", api_key=SecretStr("test-key")))
    with pytest.raises(TTSGenerationError, match="Unsupported TTS provider"):
        await engine.generate("hello")
