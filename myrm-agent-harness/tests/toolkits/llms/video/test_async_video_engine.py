"""Tests for the async video enqueue adapter and the generator's moderation failover rule.

[POS]
AsyncVideoGenerationTools enqueues one task per call and returns its id, with a worker deadline that spans the failover
chain; ModerationBlockedError aborts failover.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from pydantic import SecretStr

from myrm_agent_harness.toolkits.llms.video.async_video_engine import AsyncVideoGenerationTools
from myrm_agent_harness.toolkits.llms.video.generator import VideoGenerator
from myrm_agent_harness.toolkits.llms.video.models import ModerationBlockedError, VideoGenerationConfig
from myrm_agent_harness.toolkits.tasks import SQLiteTaskStore, TaskStatus
from tests.toolkits.llms.video.scripted_provider import ScriptedProvider

_CONFIG = {"provider": "gemini", "model": "gemini-omni-1.2-flash"}
# A provider without a minimum run deadline, for the tests where the config's own deadline must show.
_PLAIN = {"provider": "xai", "model": "grok-imagine"}


@pytest.mark.asyncio
async def test_async_video_engine_enqueues_a_task_and_returns_its_id(tmp_path: Path) -> None:
    store = SQLiteTaskStore(db_path=str(tmp_path / "video-tasks.db"))
    await store.initialize()
    config = VideoGenerationConfig(**_CONFIG, api_key=SecretStr("sk-video-test"))
    engine = AsyncVideoGenerationTools(config, store)

    task_id = await engine.generate_video(
        "a sunset over the ocean",
        user_id="user-1",
        agent_id="agent-1",
        chat_id="chat-1",
        reference_images=["media://img1"],
    )

    assert task_id.startswith("vid-")
    task = await store.get_task(task_id)
    assert task is not None
    assert task.status == TaskStatus.PENDING
    assert task.task_type == "video_generate"
    assert task.payload["prompt"] == "a sunset over the ocean"
    assert task.payload["reference_images"] == ["media://img1"]
    assert task.payload["provider"] == "gemini"
    assert task.payload["model"] == "gemini-omni-1.2-flash"
    assert task.payload["api_key"] == "sk-video-test"
    assert task.payload["agent_id"] == "agent-1"
    assert task.payload["chat_id"] == "chat-1"


@pytest.mark.asyncio
async def test_the_allowed_roots_are_snapshotted_only_when_given(tmp_path: Path) -> None:
    store = SQLiteTaskStore(db_path=str(tmp_path / "video-tasks-roots.db"))
    await store.initialize()
    engine = AsyncVideoGenerationTools(VideoGenerationConfig(**_CONFIG), store)

    scoped = await store.get_task(await engine.generate_video("a", allowed_roots=("/work/chat-1",)))
    unscoped = await store.get_task(await engine.generate_video("b"))

    assert scoped is not None
    assert scoped.payload["allowed_roots"] == ["/work/chat-1"]
    assert unscoped is not None
    assert "allowed_roots" not in unscoped.payload


@pytest.mark.asyncio
async def test_the_payload_carries_no_force_flag(tmp_path: Path) -> None:
    store = SQLiteTaskStore(db_path=str(tmp_path / "video-tasks-force.db"))
    await store.initialize()
    engine = AsyncVideoGenerationTools(VideoGenerationConfig(**_CONFIG), store)

    task_id = await engine.generate_video("a mountain scene")

    task = await store.get_task(task_id)
    assert task is not None
    assert "force" not in task.payload


@pytest.mark.asyncio
async def test_async_video_engine_applies_payload_postprocessor(tmp_path: Path) -> None:
    store = SQLiteTaskStore(db_path=str(tmp_path / "video-tasks-post.db"))
    await store.initialize()
    config = VideoGenerationConfig(**_CONFIG, api_key=SecretStr("sk-video-test"))

    def _postprocess(payload: dict[str, object]) -> dict[str, object]:
        sealed = dict(payload)
        sealed.pop("api_key", None)
        sealed["api_key_enc"] = "ciphertext"
        return sealed

    engine = AsyncVideoGenerationTools(
        config,
        store,
        payload_postprocessor=_postprocess,
    )

    task_id = await engine.generate_video("a mountain scene")
    task = await store.get_task(task_id)
    assert task is not None
    assert "api_key" not in task.payload
    assert task.payload["api_key_enc"] == "ciphertext"


def test_provider_and_model_are_required() -> None:
    with pytest.raises(ValueError):
        VideoGenerationConfig()  # type: ignore[call-arg]


@pytest.mark.asyncio
async def test_generator_moderation_blocked_error_aborts_without_retry() -> None:
    provider = ScriptedProvider(
        provider_id="mock-mod", submits=[ModerationBlockedError("Explicit moderation block: NSFW")]
    )
    registry = MagicMock()
    registry.get.return_value = provider
    config = VideoGenerationConfig(provider="mock-mod", model="mod-1", max_retries=3)

    with pytest.raises(ModerationBlockedError, match="Explicit moderation block: NSFW"):
        await VideoGenerator(config, registry).generate("unsafe scene")

    assert len(provider.submit_calls) == 1


@pytest.mark.asyncio
async def test_the_worker_deadline_spans_the_whole_failover_chain(tmp_path: Path) -> None:
    """The worker's backstop must outlast every provider run, or it cancels a run before the engine's own deadline."""
    store = SQLiteTaskStore(db_path=str(tmp_path / "video-tasks-deadline.db"))
    await store.initialize()
    fallbacks = [
        VideoGenerationConfig(provider="qwen", model="wan", timeout_seconds=200),
        VideoGenerationConfig(provider="fal", model="kling", timeout_seconds=400),
    ]
    config = VideoGenerationConfig(**_PLAIN, timeout_seconds=300, fallback_configs=fallbacks)

    task = await store.get_task(await AsyncVideoGenerationTools(config, store).generate_video("a"))

    assert task is not None
    assert task.timeout == 300 + 200 + 400 + 120


@pytest.mark.asyncio
async def test_a_single_provider_still_gets_its_own_deadline_plus_the_worker_overhead(tmp_path: Path) -> None:
    store = SQLiteTaskStore(db_path=str(tmp_path / "video-tasks-single-deadline.db"))
    await store.initialize()
    engine = AsyncVideoGenerationTools(VideoGenerationConfig(**_PLAIN, timeout_seconds=180), store)

    task = await store.get_task(await engine.generate_video("a"))

    assert task is not None
    assert task.timeout == 180 + 120


@pytest.mark.asyncio
async def test_a_provider_minimum_lifts_the_worker_deadline_with_the_run_deadline(tmp_path: Path) -> None:
    """Omni answers only when the video is done: its run deadline is never below 900 s, so the backstop must not be."""
    store = SQLiteTaskStore(db_path=str(tmp_path / "video-tasks-minimum.db"))
    await store.initialize()
    fallbacks = [VideoGenerationConfig(provider="qwen", model="wan", timeout_seconds=200)]
    config = VideoGenerationConfig(**_CONFIG, timeout_seconds=300, fallback_configs=fallbacks)

    task = await store.get_task(await AsyncVideoGenerationTools(config, store).generate_video("a"))

    assert task is not None
    assert task.timeout == 900 + 200 + 120


@pytest.mark.asyncio
async def test_a_longer_configured_deadline_still_wins_over_the_provider_minimum(tmp_path: Path) -> None:
    store = SQLiteTaskStore(db_path=str(tmp_path / "video-tasks-longer.db"))
    await store.initialize()
    engine = AsyncVideoGenerationTools(VideoGenerationConfig(**_CONFIG, timeout_seconds=1500), store)

    task = await store.get_task(await engine.generate_video("a"))

    assert task is not None
    assert task.timeout == 1500 + 120


@pytest.mark.asyncio
async def test_the_worker_deadline_follows_the_provider_an_explicit_override_picks(tmp_path: Path) -> None:
    """The override replaces the primary in the chain the generator runs, so it sets the first run's deadline."""
    store = SQLiteTaskStore(db_path=str(tmp_path / "video-tasks-override.db"))
    await store.initialize()
    fallbacks = [VideoGenerationConfig(provider="qwen", model="wan", timeout_seconds=200)]
    to_omni = AsyncVideoGenerationTools(
        VideoGenerationConfig(**_PLAIN, timeout_seconds=300, fallback_configs=fallbacks), store
    )
    from_omni = AsyncVideoGenerationTools(
        VideoGenerationConfig(**_CONFIG, timeout_seconds=300, fallback_configs=fallbacks), store
    )

    lifted = await store.get_task(await to_omni.generate_video("a", provider="gemini", model="gemini-omni-1.2-flash"))
    relaxed = await store.get_task(await from_omni.generate_video("a", provider="fal", model="kling"))

    assert lifted is not None
    assert lifted.timeout == 900 + 200 + 120
    assert relaxed is not None
    assert relaxed.timeout == 300 + 200 + 120


@pytest.mark.asyncio
async def test_a_provider_nobody_registered_gets_the_configs_own_deadline(tmp_path: Path) -> None:
    store = SQLiteTaskStore(db_path=str(tmp_path / "video-tasks-unknown.db"))
    await store.initialize()
    config = VideoGenerationConfig(provider="not-registered", model="m", timeout_seconds=250)

    task = await store.get_task(await AsyncVideoGenerationTools(config, store).generate_video("a"))

    assert task is not None
    assert task.timeout == 250 + 120
