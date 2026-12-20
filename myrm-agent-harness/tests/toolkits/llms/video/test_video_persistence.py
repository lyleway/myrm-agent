"""Fail-closed video persistence: the media callback decides whether a generation succeeded."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.llms.video.generator import VideoGenerator
from myrm_agent_harness.toolkits.llms.video.models import ProviderJob, VideoGenerationConfig, VideoGenerationError
from tests.toolkits.llms.video.scripted_provider import MP4, ScriptedProvider


def _generator(
    callback: AsyncMock | None, *, fallbacks: tuple[str, ...] = (), primary_fails: bool = False
) -> tuple[VideoGenerator, dict[str, ScriptedProvider]]:
    providers = {
        name: ScriptedProvider(
            provider_id=name,
            submits=[VideoGenerationError("primary down")]
            if primary_fails and name == "primary"
            else [ProviderJob("job-1")],
        )
        for name in ("primary", *fallbacks)
    }
    registry = MagicMock()
    registry.get.side_effect = providers.get
    config = VideoGenerationConfig(
        provider="primary",
        model="m",
        max_retries=2,
        media_callback=callback,
        fallback_configs=[VideoGenerationConfig(provider=name, model="m") for name in fallbacks],
    )
    return VideoGenerator(config, registry), providers


@pytest.mark.asyncio
async def test_the_stored_reference_is_attached_to_the_result() -> None:
    callback = AsyncMock(return_value="media://vid1")
    generator, _ = _generator(callback)

    result = await generator.generate("a sunset")

    assert result.persisted_refs == ["media://vid1"]
    assert result.to_dict()["video_urls"] == ["media://vid1"]
    assert callback.await_args is not None
    assert callback.await_args.args[:2] == (MP4, "video/mp4")


@pytest.mark.asyncio
async def test_without_a_callback_the_result_has_no_reference() -> None:
    generator, _ = _generator(None)

    result = await generator.generate("a sunset")

    assert result.persisted_refs == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "callback",
    [AsyncMock(side_effect=OSError("storage unavailable")), AsyncMock(return_value="")],
    ids=["callback-raises", "empty-reference"],
)
async def test_a_video_that_cannot_be_stored_fails_the_generation(callback: AsyncMock) -> None:
    generator, _ = _generator(callback)

    with pytest.raises(VideoGenerationError, match="Failed to store the generated video"):
        await generator.generate("a sunset")

    assert generator.error_count == 1


@pytest.mark.asyncio
async def test_a_storage_failure_never_regenerates_or_falls_back() -> None:
    callback = AsyncMock(side_effect=OSError("storage unavailable"))
    generator, providers = _generator(callback, fallbacks=("fallback",))

    with pytest.raises(VideoGenerationError, match="Failed to store"):
        await generator.generate("a sunset")

    assert len(providers["primary"].submit_calls) == 1
    assert providers["fallback"].submit_calls == []
    assert callback.await_count == 1


@pytest.mark.asyncio
async def test_a_fallback_provider_result_is_stored_through_the_primary_callback() -> None:
    callback = AsyncMock(return_value="media://vid2")
    generator, _ = _generator(callback, fallbacks=("fallback",), primary_fails=True)

    result = await generator.generate("a sunset")

    assert result.provider == "fallback"
    assert result.persisted_refs == ["media://vid2"]
    assert callback.await_count == 1
