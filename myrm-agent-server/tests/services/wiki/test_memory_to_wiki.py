"""Tests for MemoryToWikiArchiver — Memory→Wiki automatic archiving service."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import AIMessage
from myrm_agent_harness.toolkits.wiki import WikiConfig
from myrm_agent_harness.toolkits.wiki.core.types import QueryResult

from app.services.wiki.memory_to_wiki import MemoryToWikiArchiver


@pytest.fixture
def mock_llm() -> MagicMock:
    llm = MagicMock()
    llm.ainvoke = AsyncMock(return_value=AIMessage(content="[]"))
    return llm


@pytest.fixture
def wiki_config() -> WikiConfig:
    return WikiConfig()


@pytest.fixture
def archiver(tmp_path: Path, mock_llm: MagicMock, wiki_config: WikiConfig) -> MemoryToWikiArchiver:
    return MemoryToWikiArchiver(
        llm=mock_llm,
        wiki_dir=str(tmp_path / "users"),
        config=wiki_config,
    )


def _make_session_notes(
    *,
    session_id: str = "sess-123",
    primary_goal: str = "Build a knowledge management system",
    key_decisions: list[str] | None = None,
    technical_context: str = "Using Python 3.13 + FastAPI",
    important_facts: list[str] | None = None,
    open_questions: list[str] | None = None,
) -> str:
    return json.dumps(
        {
            "session_id": session_id,
            "created_at": "2026-04-20T10:00:00",
            "updated_at": "2026-04-20T11:00:00",
            "primary_goal": primary_goal,
            "key_decisions": key_decisions or ["Use wiki-based knowledge storage"],
            "technical_context": technical_context,
            "important_facts": important_facts or ["Wiki supports incremental compilation"],
            "open_questions": open_questions or ["How to handle large-scale wiki?"],
        }
    )


# ============================================================================
# Initialization
# ============================================================================


class TestArchiverInit:
    def test_creates_wiki_directory(self, archiver: MemoryToWikiArchiver) -> None:
        wiki_path = archiver.get_wiki_path()
        assert wiki_path.exists()
        assert wiki_path.is_dir()

    def test_per_user_isolation(self, tmp_path: Path, mock_llm: MagicMock) -> None:
        a1 = MemoryToWikiArchiver(mock_llm, wiki_dir=str(tmp_path / "u1"))
        a2 = MemoryToWikiArchiver(mock_llm, wiki_dir=str(tmp_path / "u2"))
        assert a1.get_wiki_path() != a2.get_wiki_path()
        assert "u1" in str(a1.get_wiki_path())
        assert "u2" in str(a2.get_wiki_path())


# ============================================================================
# archive_memory
# ============================================================================


class TestArchiveMemory:
    @pytest.mark.asyncio
    async def test_archives_valid_memory(self, archiver: MemoryToWikiArchiver) -> None:
        notes = _make_session_notes(
            primary_goal="Very detailed goal " * 30,
            technical_context="Complex tech context " * 30,
        )
        result = await archiver.archive_memory(notes, conversation_turns=15)
        assert result is True

    @pytest.mark.asyncio
    async def test_skips_when_disabled(self, tmp_path: Path, mock_llm: MagicMock) -> None:
        config = WikiConfig(auto_archive_enabled=False)
        archiver = MemoryToWikiArchiver(mock_llm, wiki_dir=str(tmp_path / "u"), config=config)
        result = await archiver.archive_memory(_make_session_notes(), 15)
        assert result is False

    @pytest.mark.asyncio
    async def test_skips_insufficient_turns(self, archiver: MemoryToWikiArchiver) -> None:
        result = await archiver.archive_memory(_make_session_notes(), conversation_turns=3)
        assert result is False

    @pytest.mark.asyncio
    async def test_skips_short_content(self, archiver: MemoryToWikiArchiver) -> None:
        short_notes = json.dumps({"session_id": "s1"})
        result = await archiver.archive_memory(short_notes, conversation_turns=15)
        assert result is False

    @pytest.mark.asyncio
    async def test_handles_invalid_json(self, archiver: MemoryToWikiArchiver) -> None:
        result = await archiver.archive_memory("not json", conversation_turns=15)
        assert result is False

    @pytest.mark.asyncio
    async def test_writes_raw_file(self, archiver: MemoryToWikiArchiver) -> None:
        notes = _make_session_notes(
            primary_goal="Detailed goal " * 50,
            technical_context="Tech " * 50,
        )
        await archiver.archive_memory(notes, conversation_turns=15)

        raw_dir = archiver.get_wiki_path().parent / "wiki" / "raw"
        if not raw_dir.exists():
            raw_dir = archiver.get_wiki_path() / "raw"

        raw_files = list(archiver._structure.raw_dir.glob("*.md"))
        assert len(raw_files) >= 1
        content = raw_files[0].read_text()
        assert "sess-123" in content


# ============================================================================
# _format_memory_as_document
# ============================================================================


class TestFormatMemory:
    def test_format_harness_session_notes(self, archiver: MemoryToWikiArchiver) -> None:
        notes = {
            "_meta": {"last_updated_message_idx": 12, "incremental_count": 1},
            "session_title": "Pricing research",
            "task_spec": "Compare competitor pricing models " * 40,
            "key_findings": "Enterprise tier starts at $99 " * 40,
        }
        doc = archiver._format_memory_as_document(notes)
        assert "# Session Notes" in doc
        assert "## Task Specification" in doc
        assert len(doc) >= 500

    @pytest.mark.asyncio
    async def test_archives_harness_session_notes_json(self, archiver: MemoryToWikiArchiver) -> None:
        notes = {
            "_meta": {"last_updated_message_idx": 15, "incremental_count": 2},
            "task_spec": "Detailed specification " * 50,
            "key_findings": "Important finding " * 50,
        }
        import json

        result = await archiver.archive_memory(
            json.dumps(notes),
            conversation_turns=15,
            chat_id="chat-abc",
        )
        assert result is True

    def test_estimate_turn_count_from_meta(self) -> None:
        import json

        payload = json.dumps({"_meta": {"last_updated_message_idx": 11}})
        assert MemoryToWikiArchiver.estimate_turn_count_from_notes(payload) == 11

    def test_format_all_fields(self, archiver: MemoryToWikiArchiver) -> None:
        notes = {
            "session_id": "s1",
            "created_at": "2026-04-20",
            "updated_at": "2026-04-21",
            "primary_goal": "Build wiki",
            "key_decisions": ["Use Python", "Use FastAPI"],
            "technical_context": "Python 3.13",
            "important_facts": ["Fact A", "Fact B"],
            "open_questions": ["Q1?"],
        }
        doc = archiver._format_memory_as_document(notes)
        assert "# Conversation: s1" in doc
        assert "## Primary Goal" in doc
        assert "Build wiki" in doc
        assert "## Key Decisions" in doc
        assert "- Use Python" in doc
        assert "## Technical Context" in doc
        assert "## Important Facts" in doc
        assert "## Open Questions" in doc
        assert "- Q1?" in doc

    def test_format_minimal_fields(self, archiver: MemoryToWikiArchiver) -> None:
        notes = {"session_id": "s2"}
        doc = archiver._format_memory_as_document(notes)
        assert "# Conversation: s2" in doc
        assert "Primary Goal" not in doc

    def test_format_empty_lists(self, archiver: MemoryToWikiArchiver) -> None:
        notes = {
            "session_id": "s3",
            "key_decisions": [],
            "important_facts": [],
            "open_questions": [],
        }
        doc = archiver._format_memory_as_document(notes)
        assert "Key Decisions" not in doc
        assert "Important Facts" not in doc


# ============================================================================
# query_wiki
# ============================================================================


class TestQueryWiki:
    @pytest.mark.asyncio
    async def test_query_returns_structured_result(self, archiver: MemoryToWikiArchiver, mock_llm: MagicMock) -> None:
        mock_llm.ainvoke.return_value = AIMessage(content="This is the answer.")

        archiver._structure.concepts_dir.mkdir(parents=True, exist_ok=True)
        (archiver._structure.concepts_dir / "test-concept.md").write_text(
            "# Test Concept\n\nSome relevant content about testing."
        )

        result = await archiver.query_wiki("What is testing?")
        assert isinstance(result, QueryResult)
        assert isinstance(result.answer, str)
        assert isinstance(result.related_articles, list)

    @pytest.mark.asyncio
    async def test_query_empty_wiki(self, archiver: MemoryToWikiArchiver) -> None:
        result = await archiver.query_wiki("anything")
        assert isinstance(result, QueryResult)
        assert "no relevant information" in result.answer.lower()
        assert result.related_articles == []


# ============================================================================
# public dirs, background worker, refused archives
# ============================================================================

_PUBLISH_RAW = "myrm_agent_harness.toolkits.wiki.pipeline.raw_gate.publish_raw"
_CAPABILITIES = "app.platform_utils.deployment_capabilities.get_deployment_capabilities"


class TestArchiverVaultSetup:
    def test_public_dirs_and_their_labels_reach_the_vault(self, tmp_path: Path, mock_llm: MagicMock) -> None:
        shared = tmp_path / "shared"
        shared.mkdir()
        archiver = MemoryToWikiArchiver(
            mock_llm,
            wiki_dir=str(tmp_path / "u"),
            public_dirs=[shared, shared],
            public_dir_labels={str(shared): "Team"},
        )

        structure = archiver._structure
        assert structure.public_dirs == [shared.resolve()]
        assert structure.public_dir_labels[str(shared.resolve())] == "Team"

    def test_a_sandbox_adds_the_mounted_public_volumes(
        self, tmp_path: Path, mock_llm: MagicMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MYRM_PUBLIC_WIKI_VOLUMES", f"{tmp_path / 'a'}; ;{tmp_path / 'b'}")

        with patch(_CAPABILITIES, return_value=SimpleNamespace(is_sandbox_instance=True)):
            archiver = MemoryToWikiArchiver(mock_llm, wiki_dir=str(tmp_path / "u"))

        assert archiver._structure.public_dirs == [tmp_path / "a", tmp_path / "b"]

    def test_a_background_worker_that_cannot_start_does_not_stop_the_archiver(self, tmp_path: Path, mock_llm: MagicMock) -> None:
        with patch(
            "myrm_agent_harness.toolkits.wiki.WikiCompiler.start_background_worker",
            side_effect=RuntimeError("no loop"),
        ):
            archiver = MemoryToWikiArchiver(mock_llm, wiki_dir=str(tmp_path / "u"))

        assert archiver.get_wiki_path().is_dir()


class TestArchiveRefusals:
    @pytest.mark.parametrize(
        "published",
        [SimpleNamespace(security_blocked=True, written=False), SimpleNamespace(security_blocked=False, written=False)],
        ids=["sensitive", "not-written"],
    )
    async def test_a_publish_that_wrote_nothing_is_not_an_archive(
        self, archiver: MemoryToWikiArchiver, published: SimpleNamespace
    ) -> None:
        notes = _make_session_notes(primary_goal="Very detailed goal " * 30, technical_context="Complex tech context " * 30)

        with patch(_PUBLISH_RAW, AsyncMock(return_value=published)):
            assert await archiver.archive_memory(notes, conversation_turns=15) is False

    async def test_notes_that_are_not_an_object_are_not_archived(self, archiver: MemoryToWikiArchiver) -> None:
        assert await archiver.archive_memory("[1, 2]", conversation_turns=15) is False

    @pytest.mark.parametrize("payload", ["not json", "[1, 2]"])
    def test_notes_without_a_message_index_count_no_turns(self, payload: str) -> None:
        assert MemoryToWikiArchiver.estimate_turn_count_from_notes(payload) == 0
