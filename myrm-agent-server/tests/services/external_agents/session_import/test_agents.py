"""Which agents can be listed and read, and how a folder named in a request is taken."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from app.config.deploy_mode import get_deploy_mode
from app.platform_utils.deployment_capabilities import _reset_capabilities_cache_for_testing
from app.services.external_agents.accounts import agent_home
from app.services.external_agents.session_import import (
    ImportableAgent,
    SessionImportError,
    SessionImportFailure,
    importable_agent,
    importable_agents,
)
from tests.support.session_import_kit import (
    FakeSource,
    FolderFakeSource,
    agent_of,
    configure_agents,
    detect_on_this_machine,
    unique,
    user_configs_in_database,
    write_claude_session,
)


@pytest.fixture(autouse=True)
def _local_deployment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("MYRM_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("DEPLOY_MODE", "local")
    get_deploy_mode.cache_clear()
    _reset_capabilities_cache_for_testing()
    yield
    get_deploy_mode.cache_clear()
    _reset_capabilities_cache_for_testing()


@pytest.fixture
def configure(monkeypatch: pytest.MonkeyPatch) -> Callable[[list[dict[str, object]]], None]:
    """Set the external agents of the user."""
    return lambda entries: configure_agents(monkeypatch, entries)


class TestTheFolderOfARequest:
    @pytest.mark.parametrize("named", [None, "", "   "])
    def test_no_folder_means_all_of_them_for_an_agent_that_can_list_everything(self, named: str | None) -> None:
        assert agent_of(FakeSource()).scope(named) is None

    @pytest.mark.parametrize("named", [None, "", "   "])
    def test_an_agent_that_answers_per_folder_must_be_given_one(self, named: str | None) -> None:
        with pytest.raises(SessionImportError) as caught:
            agent_of(FolderFakeSource()).scope(named)

        assert caught.value.reason is SessionImportFailure.FOLDER_REQUIRED

    @pytest.mark.parametrize("named", ["work", "./work", "../work", "src/app"])
    def test_a_folder_that_is_not_an_absolute_path_is_refused(self, named: str) -> None:
        with pytest.raises(SessionImportError) as caught:
            agent_of(FakeSource()).scope(named)

        assert caught.value.reason is SessionImportFailure.INVALID_FOLDER

    def test_the_home_of_the_user_is_expanded(self) -> None:
        assert agent_of(FakeSource()).scope("~/work") == os.path.join(os.path.expanduser("~"), "work")

    def test_the_path_is_tidied_so_one_folder_has_one_spelling(self) -> None:
        assert agent_of(FakeSource()).scope("/a//b/../c/") == "/a/c"

    def test_surrounding_blanks_are_not_part_of_the_path(self) -> None:
        assert agent_of(FakeSource()).scope("  /a/b  ") == "/a/b"


class TestTheAgentsThatCanBeRead:
    async def test_each_known_agent_is_listed_under_its_name_with_the_kind_it_is(
        self, configure: Callable[[list[dict[str, object]]], None]
    ) -> None:
        configure(
            [
                {"name": "claude-work", "command": "claude"},
                {"name": "codex", "command": "codex"},
                {"name": "qwen", "command": "qwen"},
            ]
        )

        agents = {agent.name: agent for agent in await importable_agents()}

        assert {name: agent.backend for name, agent in agents.items()} == {
            "claude-work": "claude",
            "codex": "codex",
            "qwen": "qwen",
        }

    async def test_whether_a_folder_is_needed_is_what_the_agents_source_says(
        self, configure: Callable[[list[dict[str, object]]], None]
    ) -> None:
        configure(
            [{"name": "claude", "command": "claude"}, {"name": "codex", "command": "codex"}, {"name": "qwen", "command": "qwen"}]
        )

        needs = {agent.name: agent.needs_folder for agent in await importable_agents()}

        assert needs == {"claude": False, "codex": False, "qwen": True}

    async def test_an_agent_that_keeps_nothing_a_host_may_read_is_left_out(
        self, configure: Callable[[list[dict[str, object]]], None]
    ) -> None:
        configure([{"name": "mystery", "command": "mystery-bin"}, {"name": "claude", "command": "claude"}])

        assert [agent.name for agent in await importable_agents()] == ["claude"]

    async def test_an_agent_the_deployment_does_not_run_is_left_out(
        self, configure: Callable[[list[dict[str, object]]], None], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        configure([{"name": "claude", "command": "claude"}, {"name": "qwen", "command": "qwen"}])
        monkeypatch.setenv("DEPLOY_MODE", "sandbox")
        get_deploy_mode.cache_clear()
        _reset_capabilities_cache_for_testing()

        assert [agent.name for agent in await importable_agents()] == ["qwen"]

    async def test_an_agent_that_is_switched_off_is_left_out(self, configure: Callable[[list[dict[str, object]]], None]) -> None:
        configure([{"name": "claude", "command": "claude", "enabled": False}, {"name": "codex", "command": "codex"}])

        assert [agent.name for agent in await importable_agents()] == ["codex"]

    async def test_an_agent_of_a_custom_command_is_read_the_way_its_transport_says(
        self, configure: Callable[[list[dict[str, object]]], None]
    ) -> None:
        configure([{"name": "my-agent", "command": "my-acp-agent", "type": "acp"}])

        (agent,) = await importable_agents()

        assert (agent.name, agent.backend, agent.needs_folder) == ("my-agent", "acp", True)

    async def test_the_account_an_agent_runs_as_decides_whose_conversations_are_read(
        self, configure: Callable[[list[dict[str, object]]], None]
    ) -> None:
        configure([{"name": "claude-home", "command": "claude"}, {"name": "claude-work", "command": "claude", "account": "work"}])
        session = unique("session")
        account_home = Path(agent_home("claude", "work") or "")
        write_claude_session(account_home, session, cwd="/work", prompt="hello")
        agents = {agent.name: agent for agent in await importable_agents()}

        work = await agents["claude-work"].source.list_sessions(limit=200)
        home = await agents["claude-home"].source.list_sessions(limit=200)

        assert session in {listed.session_id for listed in work.sessions}
        assert session not in {listed.session_id for listed in home.sessions}

    async def test_one_agent_can_be_asked_for_by_name(self, configure: Callable[[list[dict[str, object]]], None]) -> None:
        configure([{"name": "claude", "command": "claude"}, {"name": "codex", "command": "codex"}])

        agent = await importable_agent("codex")

        assert isinstance(agent, ImportableAgent) and agent.name == "codex"

    async def test_an_agent_that_cannot_be_read_is_refused_by_name(
        self, configure: Callable[[list[dict[str, object]]], None]
    ) -> None:
        configure([{"name": "claude", "command": "claude"}, {"name": "mystery", "command": "mystery-bin"}])

        for name in ("mystery", "no-such-agent"):
            with pytest.raises(SessionImportError) as caught:
                await importable_agent(name)

            assert caught.value.reason is SessionImportFailure.AGENT_NOT_FOUND


class TestTheAgentsOfAUserWhoHasNoModelProviderYet:
    """The real loaders over a database that holds the user's agents and nothing else: a fresh install after the agents are set up."""

    async def test_the_agents_the_user_set_up_are_listed_without_a_model_provider(self, monkeypatch: pytest.MonkeyPatch) -> None:
        agents: dict[str, object] = {"agents": [{"name": "claude", "command": "claude"}, {"name": "qwen", "command": "qwen"}]}

        async with user_configs_in_database(monkeypatch, {"externalAgents": agents}):
            listed = await importable_agents()

        assert [(agent.name, agent.backend) for agent in listed] == [("claude", "claude"), ("qwen", "qwen")]

    async def test_a_user_who_set_up_nothing_is_given_the_clis_found_on_this_machine(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        detect_on_this_machine(monkeypatch, [{"name": "codex", "command": "codex"}])

        async with user_configs_in_database(monkeypatch, {}):
            listed = await importable_agents()

        assert [agent.name for agent in listed] == ["codex"]

    async def test_agents_sealed_under_a_lost_key_read_as_none_set_up_so_the_clis_found_on_this_machine_are_offered(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        detect_on_this_machine(monkeypatch, [{"name": "codex", "command": "codex"}])

        async with user_configs_in_database(
            monkeypatch, {"externalAgents": {"agents": [{"name": "claude", "command": "claude"}]}}, key_lost=True
        ):
            listed = await importable_agents()

        assert [agent.name for agent in listed] == ["codex"]
