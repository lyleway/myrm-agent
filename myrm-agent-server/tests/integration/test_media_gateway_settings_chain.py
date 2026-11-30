"""Integration: a gateway saved in the personal settings is where the worker sends the image request, with the saved token.

[INPUT]
- app.services.agent.params.media::_extract_media_generation_params (POS: personal settings -> image params, no mock)
- app.ai_agents.general_agent.tool_setup::ToolSetupMixin (POS: the credential gate and the engine config it builds, no mock)
- myrm_agent_harness.toolkits.llms.image.async_image_engine::AsyncImageGenerationTools + SQLiteTaskStore (POS: the real enqueue)
- app.tasks.executors.image_executor::ImageTaskExecutor (POS: the worker side, real engine and a media library on a throwaway DB)
- tests.support.media_gateway_stub::serve_media_gateway (POS: the loopback gateway the settings point at, the only stand-in)

[OUTPUT]
- test_saved_gateway_carries_the_worker_request_to_the_gateway: settings with the gateway block in either key style -> the gateway
  receives the image request with the saved token and the result lands in the media library

[POS]
The deterministic counterpart of the real-model media E2E: no model decides whether the tool is called, so a gateway block the
credential gate accepts but the engine does not use shows up as a request that never reaches the gateway.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from myrm_agent_harness.toolkits.llms.image import ImageGenerationConfig
from myrm_agent_harness.toolkits.llms.image.async_image_engine import AsyncImageGenerationTools
from myrm_agent_harness.toolkits.tasks import SQLiteTaskStore

from app.ai_agents.agents import ImageGenerationParams
from app.ai_agents.general_agent.tool_setup import ToolSetupMixin
from app.services.agent.params.media import _extract_media_generation_params
from app.tasks.executors.image_executor import ImageTaskExecutor
from app.tasks.image_config_resolver import resolve_image_generation_config
from app.tasks.task_payload_crypto import seal_task_payload_secrets
from tests.support.media_gateway_stub import serve_media_gateway
from tests.support.media_library_env import media_library_env

_IMAGE_MODEL = "gpt-image-2.6-sunburst"
_TOKEN = "saved-gateway-token"


@pytest.fixture(autouse=True)
def _local_encryption(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The task payload seals the gateway token with the local key, as a local deployment does."""
    import app.services.config.encryption as enc_mod

    monkeypatch.setenv("DEPLOY_MODE", "local")
    enc_mod._encryption_service = None
    yield
    enc_mod._encryption_service = None


def _mounted_config(params: ImageGenerationParams) -> ImageGenerationConfig:
    """The engine config the tool setup hands the image tool for these params."""
    mixin = ToolSetupMixin.__new__(ToolSetupMixin)
    mixin.chat_id = None
    mixin.declared_allowed_roots = ()
    mixin.image_generation_params = params
    configs: list[ImageGenerationConfig] = []

    def capture(config: ImageGenerationConfig, **_: object) -> MagicMock:
        configs.append(config)
        return MagicMock()

    with patch("app.ai_agents.media_tools.create_image_generation_tool", side_effect=capture):
        mixin._setup_image_generation_tools([])
    assert len(configs) == 1, "the credential gate did not let the image tool mount"
    return configs[0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "key_names",
    [("use_gateway", "gateway_url", "auth_token"), ("useGateway", "gatewayUrl", "authToken")],
    ids=["snake_case", "camelCase"],
)
async def test_saved_gateway_carries_the_worker_request_to_the_gateway(
    key_names: tuple[str, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_key, url_key, token_key = key_names
    with serve_media_gateway() as gateway:
        settings: dict[str, object] = {
            "imageGeneration": {"model": _IMAGE_MODEL, "gatewayConfig": {use_key: True, url_key: gateway.url, token_key: _TOKEN}}
        }
        image_params, _, _ = _extract_media_generation_params(settings, None, ["image_generation"], None)
        assert image_params is not None
        config = _mounted_config(image_params)

        store = SQLiteTaskStore(db_path=str(tmp_path / "tasks.db"))
        await store.initialize()
        task_id = await AsyncImageGenerationTools(config, store, payload_postprocessor=seal_task_payload_secrets).generate_image(
            "a plain red image", user_id="user", agent_id="agent", chat_id="chat"
        )
        task = await store.get_task(task_id)
        assert task is not None
        saved_gateway = task.payload.get("gateway_config")
        assert isinstance(saved_gateway, dict) and saved_gateway.get("use_gateway") is True, (
            "the stored task does not route through the saved gateway"
        )
        assert "auth_token" not in saved_gateway, "the gateway token must be sealed in the stored task"

        async with media_library_env(tmp_path / "media", monkeypatch) as library:
            result = await ImageTaskExecutor(resolve_image_generation_config).execute(task)
            stored = await library.records()

    assert [seen.authorization for seen in gateway.requests] == [f"Bearer {_TOKEN}"]
    assert len(stored) == 1
    images = result["images"]
    assert isinstance(images, list) and len(images) == 1 and isinstance(images[0], dict)
    assert images[0]["url"] == f"media://{stored[0].id}"
