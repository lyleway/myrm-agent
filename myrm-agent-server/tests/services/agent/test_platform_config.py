"""Platform config loaders: the stored default and evolution models, the first-run table probe, the embedding gate.

[INPUT]
app.services.agent.platform_config (POS: WebUI-stored model and retrieval settings; embedding is optional)
myrm_agent_harness.toolkits.llms.core.manager::llm_manager (POS: wire-aware LLM construction, replaced by a recorder here)

[OUTPUT]
That each loader forwards exactly what the stored settings say: the credential pool and the temperature reach the LLM
manager, the background model falls back to the default one, the table probe answers for a missing, empty, foreign and
healthy database file without leaking the connection, and the embedding gate refuses a missing setting.

[POS]
Unit tests; the settings rows themselves are covered with real encrypted rows in ``tests/services/memory/test_memory_fresh_install.py``.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.api.config import ConfigIncompleteError
from myrm_agent_harness.toolkits.llms.core.manager import llm_manager
from myrm_agent_harness.toolkits.retriever.embedding.factory import EmbeddingConfig

from app.config.settings import settings
from app.core.types import ModelConfig
from app.services.agent import platform_config
from app.services.agent.platform_config import (
    _user_config_table_exists,
    load_llm_from_model_config,
    load_platform_evolution_llm,
    load_platform_evolution_model_config,
    load_platform_llm,
    load_platform_model_config,
    require_platform_embedding_config,
)

_MAIN = ModelConfig(model="openai/gpt-4o", api_key="sk-main", api_keys=["sk-main", "sk-spare"])
_BACKGROUND = ModelConfig(model="openai/gpt-4o-mini", api_key="sk-background")


@pytest.fixture
def database_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The SQLite path the first-run probe looks at, pointed at a file this test owns."""
    path = tmp_path / "data.db"
    monkeypatch.setattr(settings.database, "sqlite_path", str(path))
    return path


def test_the_probe_reports_a_missing_database_file(database_file: Path) -> None:
    assert not database_file.exists()
    assert _user_config_table_exists() is False


def test_the_probe_reports_a_database_without_the_settings_table(database_file: Path) -> None:
    with closing(sqlite3.connect(database_file)) as connection:
        connection.execute("CREATE TABLE chats (id TEXT)")

    assert _user_config_table_exists() is False


def test_the_probe_reports_a_database_with_the_settings_table(database_file: Path) -> None:
    with closing(sqlite3.connect(database_file)) as connection:
        connection.execute("CREATE TABLE user_config (config_key TEXT)")

    assert _user_config_table_exists() is True


def test_the_probe_treats_a_file_that_is_not_a_database_as_not_ready(database_file: Path) -> None:
    database_file.write_text("this is not a sqlite file, " * 8)

    assert _user_config_table_exists() is False


async def test_the_default_model_is_the_one_the_stored_settings_resolve() -> None:
    configs = SimpleNamespace(model_cfg=_MAIN)

    with patch("app.core.channel_bridge.config_loader.load_user_configs", AsyncMock(return_value=configs)):
        assert await load_platform_model_config() is _MAIN


async def test_the_llm_is_built_from_the_given_config_and_its_credential_pool() -> None:
    built = object()

    with patch.object(llm_manager, "get_llm_from_config", AsyncMock(return_value=built)) as build:
        assert await load_llm_from_model_config(_MAIN, streaming=True) is built

    build.assert_awaited_once_with(_MAIN, streaming=True, api_keys=["sk-main", "sk-spare"])


async def test_an_explicit_temperature_overrides_a_copy_and_leaves_the_stored_config_alone() -> None:
    with patch.object(llm_manager, "get_llm_from_config", AsyncMock(return_value=object())) as build:
        await load_llm_from_model_config(_MAIN, temperature=0.0)

    resolved = build.await_args_list[-1].args[0]
    assert resolved.temperature == 0.0
    assert resolved.model == _MAIN.model
    assert _MAIN.temperature is None


async def test_the_platform_llm_is_the_default_model_through_the_manager(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(platform_config, "load_platform_model_config", AsyncMock(return_value=_MAIN))
    llm = MagicMock(name="llm")
    build = AsyncMock(return_value=llm)
    monkeypatch.setattr(platform_config, "load_llm_from_model_config", build)

    assert await load_platform_llm(streaming=True, temperature=0.3) is llm

    build.assert_awaited_once_with(_MAIN, streaming=True, temperature=0.3)


async def test_the_background_model_is_used_when_the_providers_name_one() -> None:
    configs = SimpleNamespace(model_cfg=_MAIN, providers_dict={"providers": []})

    with (
        patch("app.core.channel_bridge.config_loader.load_user_configs", AsyncMock(return_value=configs)),
        patch(
            "app.core.channel_bridge.config_parsers.extract_background_evolution_model_config",
            return_value=_BACKGROUND,
        ) as extract,
    ):
        assert await load_platform_evolution_model_config() is _BACKGROUND

    extract.assert_called_once_with(configs.providers_dict)


async def test_the_default_model_stands_in_when_no_background_model_is_set() -> None:
    configs = SimpleNamespace(model_cfg=_MAIN, providers_dict={})

    with (
        patch("app.core.channel_bridge.config_loader.load_user_configs", AsyncMock(return_value=configs)),
        patch("app.core.channel_bridge.config_parsers.extract_background_evolution_model_config", return_value=None),
    ):
        assert await load_platform_evolution_model_config() is _MAIN


async def test_the_evolution_llm_is_deterministic_unless_asked_otherwise(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(platform_config, "load_platform_evolution_model_config", AsyncMock(return_value=_BACKGROUND))
    llm = MagicMock(name="llm")
    build = AsyncMock(return_value=llm)
    monkeypatch.setattr(platform_config, "load_llm_from_model_config", build)

    assert await load_platform_evolution_llm() is llm

    build.assert_awaited_once_with(_BACKGROUND, streaming=False, temperature=0.0)


async def test_a_required_embedding_is_the_stored_one(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = EmbeddingConfig(model="text-embedding-3-small", api_key="sk-embedding")
    monkeypatch.setattr(platform_config, "load_platform_embedding_config", AsyncMock(return_value=stored))

    assert await require_platform_embedding_config() is stored


async def test_a_required_embedding_that_is_not_stored_names_where_to_set_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(platform_config, "load_platform_embedding_config", AsyncMock(return_value=None))

    with pytest.raises(ConfigIncompleteError) as refusal:
        await require_platform_embedding_config()

    assert refusal.value.error_code == "embedding_not_configured"
    assert "Settings > Retrieval" in refusal.value.user_friendly_message["en"]
    assert "设置 > 检索" in refusal.value.user_friendly_message["zh"]
