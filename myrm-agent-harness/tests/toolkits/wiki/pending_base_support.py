"""Shared stand-ins for the pending-draft base tests: page text, a stubbed index, a compiler whose model can be
interrupted mid-answer, and readers of the page and the queue."""

from unittest.mock import AsyncMock, MagicMock

from langchain_core.messages import AIMessage

from myrm_agent_harness.toolkits.wiki.core.config import WikiCompileConfig, WikiConfig
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.core.types import ConceptInfo
from myrm_agent_harness.toolkits.wiki.pipeline.compiler import WikiCompiler
from myrm_agent_harness.toolkits.wiki.pipeline.pending import WikiPendingEditsManager
from myrm_agent_harness.toolkits.wiki.pipeline.publication import publish_concept_article, read_page_fingerprint
from myrm_agent_harness.toolkits.wiki.retrieval.indexer import WikiIndexer

TOPIC = "Topic"
CONCEPT = ConceptInfo(name=TOPIC, definition="d", source_files=["topic.md"], related_concepts=["Beta"])


def page(text: str) -> str:
    return f"---\ntype: concept\n---\n\n## Compiled Truth\n{text}\n\n## Timeline\n- 2026-01-01: created\n"


def make_indexer() -> AsyncMock:
    mock = AsyncMock(spec=WikiIndexer)
    mock.upsert = AsyncMock()
    mock.extract_and_upsert_edges = MagicMock()
    return mock


async def publish(structure: WikiStructure, indexer: AsyncMock, text: str, name: str = TOPIC) -> None:
    await publish_concept_article(structure, indexer, name, page(text))


async def stage_over_current_page(
    manager: WikiPendingEditsManager, structure: WikiStructure, text: str, name: str = TOPIC
) -> int:
    return await manager.stage_pending_edit(name, page(text), base_fingerprint=read_page_fingerprint(structure, name))


def page_text(structure: WikiStructure, name: str = TOPIC) -> str:
    return structure.get_concept_file_path(name).read_text(encoding="utf-8")


def pending_ids(manager: WikiPendingEditsManager) -> list[int]:
    return [edit["id"] for edit in manager.get_pending_edits()]


def generating_llm(structure: WikiStructure, during_generation: str | None) -> AsyncMock:
    """An LLM that, while it answers, lets somebody save the page it was asked to rewrite."""

    async def ainvoke(_messages: object) -> AIMessage:
        if during_generation is not None:
            structure.get_concept_file_path(TOPIC).write_text(page(during_generation), encoding="utf-8")
        return AIMessage(content="## Compiled Truth\nGenerated from version zero.")

    llm = AsyncMock()
    llm.ainvoke.side_effect = ainvoke
    return llm


def make_compiler(llm: AsyncMock, structure: WikiStructure, indexer: AsyncMock) -> WikiCompiler:
    return WikiCompiler(llm, structure, WikiConfig(), WikiCompileConfig(require_approval=True), indexer=indexer)
