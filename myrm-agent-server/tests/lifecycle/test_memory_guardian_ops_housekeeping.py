"""Memory guardian housekeeping: archive purge, blind-spot harvesting without a model or patches, transcript directory choice.

[INPUT]
app.lifecycle.memory_guardian_ops (POS: maintenance operations the guardian runs on a schedule, without a user session)
app.database.connection::get_session (POS: database session factory, replaced by a fake that lists fixed messages)

[OUTPUT]
That the archive purge reports memories and rules together, that blind-spot harvesting writes nothing and asks no model when
no candidate exists, learns from the explicit missed query or else the flagged message, reports nothing when the background
model is unavailable or finds no patch, queues each new patch once while skipping titles already awaiting review, and that
the external transcript sync indexes only a directory that exists, taken from the environment first, then the default one.

[POS]
Unit tests against fake sessions; the harvest that creates approvals runs against a real database in
``test_knowledge_patch_approval_integration.py``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.toolkits.memory.strategies.blind_spot import BlindSpotKnowledgePatch, PatchTargetType

from app.lifecycle.memory_guardian_ops import (
    harvest_session_blind_spots,
    purge_expired_archives,
    sync_external_harness_transcripts,
)

_GET_SESSION = "app.database.connection.get_session"
_EXTRACT = "myrm_agent_harness.toolkits.memory.strategies.blind_spot.extract_blind_spot_patches"
_EVOLUTION_LLM = "app.services.agent.platform_config.load_platform_evolution_llm"
_LOCALE = "app.core.channel_bridge.locale_provider.resolve_user_locale"
_CREATE_APPROVAL = "app.services.approvals.registry.ApprovalRegistry.create_approval"
_SYNC_SERVICE = "app.services.memory.imports.external_transcript_sync.ExternalTranscriptSyncService"


def _message(extra_data: object, *, content: str = "How do I rotate the API keys?") -> SimpleNamespace:
    return SimpleNamespace(extra_data=extra_data, role="user", content=content, chat_id="chat-1", created_at=None)


def _listing(*messages: SimpleNamespace, pending: tuple[object, ...] = ()) -> object:
    """A ``get_session`` replacement: the message query lists ``messages``, the pending-patch query lists ``pending`` payloads."""

    @asynccontextmanager
    async def session() -> AsyncIterator[MagicMock]:
        result = MagicMock()
        result.scalars.return_value.all.return_value = list(messages)
        result.all.return_value = [(payload,) for payload in pending]
        db = MagicMock()
        db.execute = AsyncMock(return_value=result)
        yield db

    return session


def _committing_session() -> tuple[object, MagicMock]:
    """A ``get_session`` replacement yielding one database handle whose commit can be observed."""
    db = MagicMock()
    db.commit = AsyncMock()

    @asynccontextmanager
    async def session() -> AsyncIterator[MagicMock]:
        yield db

    return session, db


def _knowledge_patch(title: str) -> BlindSpotKnowledgePatch:
    return BlindSpotKnowledgePatch(
        title=title,
        target_type=PatchTargetType.PROCEDURAL,
        content="Rotate keys every 90 days and revoke the old one.",
        trigger_condition="API key rotation",
        rationale="The same question was missed twice",
        confidence=0.8,
        source_queries=["How do I rotate the API keys?"],
        suggested_action="Add a rotation runbook",
    )


async def test_the_archive_purge_reports_memories_and_rules_together() -> None:
    manager = MagicMock()
    manager.purge_expired_archived_memories = AsyncMock(return_value=3)
    manager.purge_expired_archived_rules = AsyncMock(return_value=2)

    assert await purge_expired_archives(manager) == 5


async def test_a_harvest_without_any_candidate_never_asks_a_model() -> None:
    # Neither a malformed ``extra_data`` nor an unflagged message makes a candidate.
    messages = (_message(["not", "a", "mapping"]), _message({"note": "plain"}))

    with (
        patch(_GET_SESSION, _listing(*messages)),
        patch(_EVOLUTION_LLM, AsyncMock()) as load_llm,
        patch(_EXTRACT, AsyncMock()) as extract,
    ):
        assert await harvest_session_blind_spots() == 0

    load_llm.assert_not_awaited()
    extract.assert_not_awaited()


async def test_a_harvest_reports_nothing_when_the_background_model_is_unavailable() -> None:
    with (
        patch(_GET_SESSION, _listing(_message({"blind_spot_candidate": True}))),
        patch(_EVOLUTION_LLM, AsyncMock(side_effect=RuntimeError("no background model"))),
        patch(_EXTRACT, AsyncMock()) as extract,
    ):
        assert await harvest_session_blind_spots() == 0

    extract.assert_not_awaited()


@pytest.mark.parametrize(
    "report",
    [SimpleNamespace(skipped=True, has_patches=True, patches=[]), SimpleNamespace(skipped=False, has_patches=False, patches=[])],
    ids=["skipped", "no-patches"],
)
async def test_a_harvest_that_yields_no_patch_creates_no_approval(report: SimpleNamespace) -> None:
    with (
        patch(_GET_SESSION, _listing(_message({"thumbs_down": True}))),
        patch(_EVOLUTION_LLM, AsyncMock(return_value=object())),
        patch(_EXTRACT, AsyncMock(return_value=report)) as extract,
        patch("app.services.approvals.registry.ApprovalRegistry.create_approval", AsyncMock()) as create_approval,
    ):
        assert await harvest_session_blind_spots() == 0

    extract.assert_awaited_once()
    (candidates, _llm) = extract.await_args_list[-1].args
    assert [candidate.query for candidate in candidates] == ["How do I rotate the API keys?"]
    assert candidates[0].thumbs_down is True
    create_approval.assert_not_awaited()


@pytest.mark.parametrize(
    ("extra_data", "expected_query", "expected_correction"),
    [
        pytest.param(
            {"missed_query": "  alertmanager webhook setup "}, "alertmanager webhook setup", None, id="explicit-missed-query"
        ),
        pytest.param(
            {"missed_query": "   ", "thumbs_down": True}, "How do I rotate the API keys?", None, id="blank-missed-query"
        ),
        pytest.param(
            {"user_correction": "Use the v2 endpoint"}, "How do I rotate the API keys?", "Use the v2 endpoint", id="correction"
        ),
    ],
)
async def test_a_harvest_learns_from_the_missed_query_else_from_the_flagged_message(
    extra_data: dict[str, object], expected_query: str, expected_correction: str | None
) -> None:
    report = SimpleNamespace(skipped=True, has_patches=False, patches=[])

    with (
        patch(_GET_SESSION, _listing(_message(extra_data))),
        patch(_EVOLUTION_LLM, AsyncMock(return_value=object())),
        patch(_EXTRACT, AsyncMock(return_value=report)) as extract,
    ):
        assert await harvest_session_blind_spots() == 0

    (candidates, _llm) = extract.await_args_list[-1].args
    assert [candidate.query for candidate in candidates] == [expected_query]
    assert candidates[0].user_correction == expected_correction


async def test_a_harvest_queues_each_new_patch_once_and_skips_titles_already_awaiting_review() -> None:
    patches = [
        _knowledge_patch("rotate api keys"),  # already pending: titles compare without case or padding
        _knowledge_patch("Pin dependencies"),
        _knowledge_patch("PIN DEPENDENCIES "),  # the model repeated itself within the same run
    ]
    report = SimpleNamespace(skipped=False, has_patches=True, patches=patches)
    # Pending approvals whose payload has no title, or is not a mapping at all, never block a patch.
    pending = ({"title": "  Rotate API Keys "}, {"note": "no title"}, "not a payload")

    with (
        patch(_GET_SESSION, _listing(_message({"blind_spot_candidate": True}), pending=pending)),
        patch(_EVOLUTION_LLM, AsyncMock(return_value=object())),
        patch(_EXTRACT, AsyncMock(return_value=report)),
        patch(_LOCALE, AsyncMock(return_value="en")),
        patch(_CREATE_APPROVAL, AsyncMock()) as create_approval,
    ):
        assert await harvest_session_blind_spots() == 1

    create_approval.assert_awaited_once()
    queued = create_approval.await_args_list[-1].kwargs
    assert queued["action_type"] == "knowledge_patch"
    assert "Pin dependencies" in queued["reason"]
    assert queued["payload"] == {
        "title": "Pin dependencies",
        "target_type": "procedural",
        "content": "Rotate keys every 90 days and revoke the old one.",
        "trigger_condition": "API key rotation",
        "rationale": "The same question was missed twice",
        "confidence": 0.8,
        "source_queries": ["How do I rotate the API keys?"],
        "suggested_action": "Add a rotation runbook",
    }


async def test_the_transcript_directory_from_the_environment_is_indexed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXTERNAL_TRANSCRIPT_DIR", str(tmp_path))
    session, db = _committing_session()
    service = MagicMock()
    service.sync_directory = AsyncMock(return_value=SimpleNamespace(new_turns=4, synced_files=2))

    with patch(_GET_SESSION, session), patch(_SYNC_SERVICE, return_value=service):
        assert await sync_external_harness_transcripts() == 4

    service.sync_directory.assert_awaited_once_with(db, tmp_path, source="external:claude_code")
    db.commit.assert_awaited_once()


async def test_the_default_claude_projects_directory_is_indexed_when_nothing_is_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    projects = tmp_path / ".claude" / "projects"
    projects.mkdir(parents=True)
    monkeypatch.delenv("EXTERNAL_TRANSCRIPT_DIR", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    session, db = _committing_session()
    service = MagicMock()
    service.sync_directory = AsyncMock(return_value=SimpleNamespace(new_turns=2, synced_files=1))

    with patch(_GET_SESSION, session), patch(_SYNC_SERVICE, return_value=service):
        assert await sync_external_harness_transcripts() == 2

    service.sync_directory.assert_awaited_once_with(db, projects, source="external:claude_code")


async def test_a_transcript_directory_that_does_not_exist_is_not_indexed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXTERNAL_TRANSCRIPT_DIR", str(tmp_path / "missing"))

    with patch(_SYNC_SERVICE) as service:
        assert await sync_external_harness_transcripts() == 0

    service.assert_not_called()


async def test_without_a_configured_or_default_transcript_directory_nothing_is_indexed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("EXTERNAL_TRANSCRIPT_DIR", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    with patch(_SYNC_SERVICE) as service:
        assert await sync_external_harness_transcripts() == 0

    service.assert_not_called()
