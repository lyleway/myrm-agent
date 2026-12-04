"""The saved-session API: who may ask, the conversations of a real Claude Code home listed and brought in, and every refusal."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from myrm_agent_harness.api import CanonicalTurnRole, SessionSourceError, SessionSourceErrorCode
from sqlalchemy import select

from app.api.external_agents import sessions_router
from app.config.deploy_mode import get_deploy_mode
from app.database.models import Chat, Message
from app.platform_utils import get_session_factory
from app.platform_utils.deployment_capabilities import _reset_capabilities_cache_for_testing
from app.services.external_agents.accounts import agent_home
from app.services.external_agents.session_import import ImportableAgent, SessionImportError, SessionImportFailure
from tests.support.session_import_kit import (
    FakeSource,
    FolderFakeSource,
    agent_of,
    configure_agents,
    create_task,
    parse_result,
    turn,
    unique,
    user_configs_in_database,
    write_claude_session,
)
from tests.support.session_worktree_api import reason_of

_BASE = "/api/v1/external-agents/sessions"
_LOCAL = {"x-test-zone": "local_trusted"}
_REMOTE = {"x-test-zone": "remote_exposed"}
_USER = CanonicalTurnRole.USER
_ASSISTANT = CanonicalTurnRole.ASSISTANT


def _claude_home() -> Path:
    home = agent_home("claude", "work")
    assert home is not None
    return Path(home)


@pytest.fixture
def claude(monkeypatch: pytest.MonkeyPatch) -> Path:
    """One configured Claude Code agent, run as an account, and the home its sessions are kept in."""
    configure_agents(monkeypatch, [{"name": "claude", "command": "claude", "account": "work"}])
    return _claude_home()


def _serve(monkeypatch: pytest.MonkeyPatch, source: FakeSource, *, name: str = "fake") -> None:
    """Make ``source`` the saved sessions of the agent ``name`` (the others are unknown)."""

    async def importable_agent(wanted: str) -> ImportableAgent:
        if wanted != name:
            raise SessionImportError(SessionImportFailure.AGENT_NOT_FOUND, f"No agent named '{wanted}' keeps sessions")
        return agent_of(source, name=name)

    monkeypatch.setattr(sessions_router, "importable_agent", importable_agent)


class TestTheAgentsOfThisMachine:
    async def test_a_trusted_connection_is_told_which_agents_keep_conversations(
        self, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        configure_agents(monkeypatch, [{"name": "claude", "command": "claude"}, {"name": "qwen", "command": "qwen"}])

        response = await client.get(f"{_BASE}/agents", headers=_LOCAL)

        assert response.status_code == 200
        assert response.json() == {
            "available": True,
            "reason": None,
            "agents": [
                {"name": "claude", "backend": "claude", "needs_folder": False},
                {"name": "qwen", "backend": "qwen", "needs_folder": True},
            ],
        }

    async def test_the_agents_are_listed_before_any_model_provider_is_set_up(
        self, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        agents: dict[str, object] = {"agents": [{"name": "claude", "command": "claude"}, {"name": "qwen", "command": "qwen"}]}

        async with user_configs_in_database(monkeypatch, {"externalAgents": agents}):
            response = await client.get(f"{_BASE}/agents", headers=_LOCAL)

        assert response.status_code == 200
        assert response.json() == {
            "available": True,
            "reason": None,
            "agents": [
                {"name": "claude", "backend": "claude", "needs_folder": False},
                {"name": "qwen", "backend": "qwen", "needs_folder": True},
            ],
        }

    @pytest.mark.parametrize("zone", ["remote_exposed", "unknown"])
    async def test_a_remote_or_undescribed_connection_is_told_it_is_not_available_not_refused(
        self, client: httpx.AsyncClient, claude: Path, zone: str
    ) -> None:
        response = await client.get(f"{_BASE}/agents", headers={"x-test-zone": zone})

        assert response.status_code == 200
        assert response.json() == {"available": False, "reason": "remote", "agents": []}

    async def test_a_hosted_deployment_is_told_so(
        self, client: httpx.AsyncClient, claude: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEPLOY_MODE", "sandbox")
        get_deploy_mode.cache_clear()
        _reset_capabilities_cache_for_testing()

        response = await client.get(f"{_BASE}/agents", headers=_LOCAL)

        assert response.json() == {"available": False, "reason": "deployment", "agents": []}


class TestWhoMayList:
    async def test_a_remote_connection_may_not_list_and_is_told_with_a_conflict_not_a_forbidden(
        self, client: httpx.AsyncClient, claude: Path
    ) -> None:
        response = await client.get(_BASE, params={"agent": "claude"}, headers=_REMOTE)

        assert (response.status_code, reason_of(response.json())) == (409, "remote")

    async def test_a_remote_connection_may_not_import_either(self, client: httpx.AsyncClient, claude: Path) -> None:
        response = await client.post(f"{_BASE}/import", json={"agent": "claude", "session_id": "x"}, headers=_REMOTE)

        assert (response.status_code, reason_of(response.json())) == (409, "remote")

    async def test_a_hosted_deployment_refuses_both(
        self, client: httpx.AsyncClient, claude: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("DEPLOY_MODE", "sandbox")
        get_deploy_mode.cache_clear()
        _reset_capabilities_cache_for_testing()

        listed = await client.get(_BASE, params={"agent": "claude"}, headers=_LOCAL)
        imported = await client.post(f"{_BASE}/import", json={"agent": "claude", "session_id": "x"}, headers=_LOCAL)

        assert (listed.status_code, reason_of(listed.json())) == (409, "deployment")
        assert (imported.status_code, reason_of(imported.json())) == (409, "deployment")


class TestFromTheListToTheChat:
    async def test_a_session_of_claude_code_is_listed_imported_and_then_opened_by_the_chat_it_became(
        self, client: httpx.AsyncClient, claude: Path, tmp_path: Path
    ) -> None:
        session = unique("session")
        folder = tmp_path / "project"
        folder.mkdir()
        write_claude_session(claude, session, cwd=str(folder), prompt="fix the build", answer="The build passes now.")

        listed = (await client.get(_BASE, params={"agent": "claude"}, headers=_LOCAL)).json()
        mine = next(item for item in listed["sessions"] if item["session_id"] == session)
        imported = await client.post(f"{_BASE}/import", json={"agent": "claude", "session_id": session}, headers=_LOCAL)
        again = await client.post(f"{_BASE}/import", json={"agent": "claude", "session_id": session}, headers=_LOCAL)
        relisted = (await client.get(_BASE, params={"agent": "claude"}, headers=_LOCAL)).json()

        assert (mine["title"], mine["cwd"], mine["chat_id"], mine["task_id"]) == ("fix the build", str(folder), None, None)
        assert imported.status_code == 200 and imported.json()["created"] is True and imported.json()["continues"] is True
        chat_id = imported.json()["chat_id"]
        assert again.json() == {"chat_id": chat_id, "created": False, "continues": True}
        assert next(item for item in relisted["sessions"] if item["session_id"] == session)["chat_id"] == chat_id
        async with get_session_factory()() as db:
            chat = await db.get(Chat, chat_id)
            contents = list(
                (
                    await db.execute(
                        select(Message.role, Message.content)
                        .where(Message.chat_id == chat_id)
                        .order_by(Message.created_at, Message.id)
                    )
                )
            )
        assert chat is not None and chat.title == "fix the build"
        assert contents == [("user", "fix the build"), ("assistant", "The build passes now.")]

    async def test_the_list_can_be_narrowed_to_one_folder(self, client: httpx.AsyncClient, claude: Path) -> None:
        here, there = unique("here"), unique("there")
        write_claude_session(claude, here, cwd="/work/here", prompt="here")
        write_claude_session(claude, there, cwd="/work/there", prompt="there")

        narrowed = (await client.get(_BASE, params={"agent": "claude", "folder": "/work/here/"}, headers=_LOCAL)).json()

        assert {item["session_id"] for item in narrowed["sessions"]} == {here}

    async def test_the_page_is_cut_by_the_limit_and_continues_from_the_cursor(
        self, client: httpx.AsyncClient, claude: Path
    ) -> None:
        names = [unique("s") for _ in range(3)]
        for name in names:
            write_claude_session(claude, name, cwd="/work/paged", prompt=name)

        first = (await client.get(_BASE, params={"agent": "claude", "folder": "/work/paged", "limit": 2}, headers=_LOCAL)).json()
        second = (
            await client.get(
                _BASE,
                params={"agent": "claude", "folder": "/work/paged", "limit": 2, "cursor": first["next_cursor"]},
                headers=_LOCAL,
            )
        ).json()

        seen = [item["session_id"] for item in first["sessions"]] + [item["session_id"] for item in second["sessions"]]
        assert sorted(seen) == sorted(names) and len(first["sessions"]) == 2 and second["next_cursor"] is None

    async def test_a_conversation_a_kanban_task_continues_is_not_split_by_importing_it(
        self, client: httpx.AsyncClient, board_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        session = unique("s")
        await create_task(board_id, agent="fake", cli_session_id=session)
        _serve(monkeypatch, FakeSource(results={session: parse_result(session, [turn(_USER, "hi"), turn(_ASSISTANT, "hello")])}))

        response = await client.post(f"{_BASE}/import", json={"agent": "fake", "session_id": session}, headers=_LOCAL)

        assert (response.status_code, reason_of(response.json())) == (409, "in_use_by_task")


class TestEveryRefusalSaysWhy:
    @pytest.mark.parametrize("reason", list(SessionImportFailure))
    def test_each_reason_has_an_answer(self, reason: SessionImportFailure) -> None:
        answer = sessions_router._error(SessionImportError(reason, "why"))

        assert answer.status_code in {400, 404, 409, 424}

    @pytest.mark.parametrize(
        ("code", "status", "reason"),
        [
            (SessionSourceErrorCode.INVALID_CURSOR, 400, "invalid_cursor"),
            (SessionSourceErrorCode.UNSUPPORTED, 409, "unsupported"),
            (SessionSourceErrorCode.UNAVAILABLE, 424, "source_unavailable"),
        ],
    )
    async def test_a_list_the_agent_cannot_give(
        self, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, code: SessionSourceErrorCode, status: int, reason: str
    ) -> None:
        _serve(monkeypatch, FakeSource(failure=SessionSourceError(code, "the agent says no")))

        response = await client.get(_BASE, params={"agent": "fake"}, headers=_LOCAL)

        assert (response.status_code, reason_of(response.json())) == (status, reason)

    @pytest.mark.parametrize(
        ("code", "status", "reason"),
        [
            (SessionSourceErrorCode.NOT_FOUND, 404, "session_not_found"),
            (SessionSourceErrorCode.UNSUPPORTED, 409, "unsupported"),
            (SessionSourceErrorCode.UNAVAILABLE, 424, "source_unavailable"),
            (SessionSourceErrorCode.TOO_LARGE, 409, "too_large"),
        ],
    )
    async def test_a_conversation_the_agent_cannot_give(
        self, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, code: SessionSourceErrorCode, status: int, reason: str
    ) -> None:
        _serve(monkeypatch, FakeSource(failure=SessionSourceError(code, "the agent says no")))

        response = await client.post(f"{_BASE}/import", json={"agent": "fake", "session_id": "s"}, headers=_LOCAL)

        assert (response.status_code, reason_of(response.json())) == (status, reason)

    async def test_a_conversation_with_nothing_to_show(self, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
        session = unique("s")
        _serve(monkeypatch, FakeSource(results={session: parse_result(session, [turn(_USER, " ")])}))

        response = await client.post(f"{_BASE}/import", json={"agent": "fake", "session_id": session}, headers=_LOCAL)

        assert (response.status_code, reason_of(response.json())) == (409, "empty")

    async def test_an_agent_that_keeps_nothing_to_read(self, client: httpx.AsyncClient, claude: Path) -> None:
        listed = await client.get(_BASE, params={"agent": "nobody"}, headers=_LOCAL)
        imported = await client.post(f"{_BASE}/import", json={"agent": "nobody", "session_id": "s"}, headers=_LOCAL)

        assert (listed.status_code, reason_of(listed.json())) == (404, "agent_not_found")
        assert (imported.status_code, reason_of(imported.json())) == (404, "agent_not_found")

    async def test_an_agent_that_answers_per_folder_is_not_asked_without_one(
        self, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = FolderFakeSource()
        _serve(monkeypatch, source)

        listed = await client.get(_BASE, params={"agent": "fake"}, headers=_LOCAL)
        imported = await client.post(f"{_BASE}/import", json={"agent": "fake", "session_id": "s"}, headers=_LOCAL)

        assert (listed.status_code, reason_of(listed.json())) == (400, "folder_required")
        assert (imported.status_code, reason_of(imported.json())) == (400, "folder_required")
        assert source.listed == [] and source.read == []

    async def test_a_folder_that_is_not_an_absolute_path(self, client: httpx.AsyncClient, claude: Path) -> None:
        response = await client.get(_BASE, params={"agent": "claude", "folder": "relative/dir"}, headers=_LOCAL)

        assert (response.status_code, reason_of(response.json())) == (400, "invalid_folder")

    @pytest.mark.parametrize("params", [{}, {"agent": ""}, {"agent": "claude", "limit": 0}, {"agent": "claude", "limit": 201}])
    async def test_a_request_the_routes_cannot_read_is_a_validation_error(
        self, client: httpx.AsyncClient, claude: Path, params: dict[str, str | int]
    ) -> None:
        response = await client.get(_BASE, params=params, headers=_LOCAL)

        assert response.status_code == 422

    @pytest.mark.parametrize(
        "body",
        [{}, {"agent": "claude"}, {"session_id": "s"}, {"agent": "", "session_id": "s"}, {"agent": "claude", "session_id": ""}],
    )
    async def test_an_import_that_names_no_agent_or_no_session_is_a_validation_error(
        self, client: httpx.AsyncClient, claude: Path, body: dict[str, object]
    ) -> None:
        response = await client.post(f"{_BASE}/import", json=body, headers=_LOCAL)

        assert response.status_code == 422
