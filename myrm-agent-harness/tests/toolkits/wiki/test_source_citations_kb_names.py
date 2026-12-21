"""Tests for the knowledge-base name a cited page is shown under."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.core.types import QueryResult, SourceSnippet
from myrm_agent_harness.toolkits.wiki.retrieval.source_citations import (
    build_wiki_query_sources,
    resolve_snippet_kb_name,
)

_DEFAULT_NAME = "LLM-Wiki"
_PAGE = "deploys"


def _write_page(wiki_root: Path, page: str = _PAGE) -> SourceSnippet:
    """Create one concept page under `wiki_root` and return the snippet that cites it."""
    page_file = wiki_root / "wiki" / "concepts" / f"{page}.md"
    page_file.parent.mkdir(parents=True, exist_ok=True)
    page_file.write_text(f"# {page}\n\nHow {page} work.\n", encoding="utf-8")
    return SourceSnippet(article_path=page, article_name=page, snippet=f"How {page} work.")


def test_without_a_vault_every_page_has_the_default_name() -> None:
    snippet = SourceSnippet(article_path=_PAGE, article_name=_PAGE, snippet="")

    assert resolve_snippet_kb_name(snippet, None) == _DEFAULT_NAME


def test_a_page_no_wiki_holds_has_the_default_name(tmp_path: Path) -> None:
    structure = WikiStructure(tmp_path / "local", public_dirs=[tmp_path / "eng-handbook"])
    missing = SourceSnippet(article_path="nowhere", article_name="nowhere", snippet="")

    assert resolve_snippet_kb_name(missing, structure) == _DEFAULT_NAME


def test_a_page_of_the_local_vault_has_the_default_name_even_when_a_mounted_wiki_holds_it_too(tmp_path: Path) -> None:
    local, handbook = tmp_path / "local", tmp_path / "eng-handbook"
    snippet = _write_page(local)
    _write_page(handbook)
    structure = WikiStructure(local, public_dirs=[handbook], public_dir_labels={str(handbook): "Engineering Handbook"})

    assert resolve_snippet_kb_name(snippet, structure) == _DEFAULT_NAME


def test_a_mounted_wiki_is_named_by_the_label_given_for_its_path(tmp_path: Path) -> None:
    handbook = tmp_path / "eng-handbook"
    snippet = _write_page(handbook)
    structure = WikiStructure(
        tmp_path / "local",
        public_dirs=[handbook],
        public_dir_labels={str(handbook): "Engineering Handbook"},
    )

    assert resolve_snippet_kb_name(snippet, structure) == "Engineering Handbook"


def test_a_label_given_for_the_resolved_path_names_a_mount_spelled_with_a_detour(tmp_path: Path) -> None:
    (tmp_path / "detour").mkdir()
    handbook = tmp_path / "eng-handbook"
    snippet = _write_page(handbook)
    structure = WikiStructure(
        tmp_path / "local",
        public_dirs=[tmp_path / "detour" / ".." / "eng-handbook"],
        public_dir_labels={str(handbook.resolve()): "Resolved Label"},
    )

    assert resolve_snippet_kb_name(snippet, structure) == "Resolved Label"


def test_a_label_given_for_another_spelling_of_the_path_names_the_mount(tmp_path: Path) -> None:
    handbook = tmp_path / "eng-handbook"
    snippet = _write_page(handbook)
    structure = WikiStructure(
        tmp_path / "local",
        public_dirs=[handbook],
        public_dir_labels={
            str(tmp_path / "unrelated"): "Unrelated",
            str(handbook / "wiki" / ".."): "Spelled Differently",
        },
    )

    assert resolve_snippet_kb_name(snippet, structure) == "Spelled Differently"


def test_a_label_given_for_the_directory_name_names_the_mount(tmp_path: Path) -> None:
    handbook = tmp_path / "eng-handbook"
    snippet = _write_page(handbook)
    structure = WikiStructure(
        tmp_path / "local", public_dirs=[handbook], public_dir_labels={"eng-handbook": "By Directory Name"}
    )

    assert resolve_snippet_kb_name(snippet, structure) == "By Directory Name"


def test_a_mounted_wiki_is_named_by_label_then_meta_file_then_purpose_title_then_directory(tmp_path: Path) -> None:
    handbook = tmp_path / "eng-handbook"
    snippet = _write_page(handbook)
    purpose = handbook / "wiki" / "purpose.md"
    purpose.write_text("Intro line\n# Purpose Title\n", encoding="utf-8")
    meta = handbook / ".kb_meta.json"
    meta.write_text(json.dumps({"name": "Meta Name"}), encoding="utf-8")
    labelled = WikiStructure(tmp_path / "local", public_dirs=[handbook], public_dir_labels={str(handbook): "Label"})
    unlabelled = WikiStructure(tmp_path / "local", public_dirs=[handbook])

    assert resolve_snippet_kb_name(snippet, labelled) == "Label"
    assert resolve_snippet_kb_name(snippet, unlabelled) == "Meta Name"
    meta.unlink()
    assert resolve_snippet_kb_name(snippet, unlabelled) == "Purpose Title"
    purpose.unlink()
    assert resolve_snippet_kb_name(snippet, unlabelled) == "eng-handbook"


@pytest.mark.parametrize(
    ("relative_path", "content"),
    [
        pytest.param(".kb_meta.json", b"{not json", id="meta-file-is-not-json"),
        pytest.param(".kb_meta.json", b'["eng"]', id="meta-file-is-not-an-object"),
        pytest.param(".kb_meta.json", b'{"name": ""}', id="meta-file-has-an-empty-name"),
        pytest.param("wiki/purpose.md", b"No heading here.\n", id="purpose-has-no-heading"),
        pytest.param("wiki/purpose.md", b"a\nb\nc\nd\ne\n# Too Late\n", id="purpose-heading-is-after-the-fifth-line"),
        pytest.param("wiki/purpose.md", b"# #\n", id="purpose-heading-has-no-title"),
        pytest.param("wiki/purpose.md", b"\xff\xfe\x00", id="purpose-is-not-text"),
    ],
)
def test_a_name_source_that_gives_no_name_leaves_the_directory_name(
    tmp_path: Path, relative_path: str, content: bytes
) -> None:
    handbook = tmp_path / "eng-handbook"
    snippet = _write_page(handbook)
    (handbook / relative_path).write_bytes(content)
    structure = WikiStructure(tmp_path / "local", public_dirs=[handbook])

    assert resolve_snippet_kb_name(snippet, structure) == "eng-handbook"


def test_a_page_is_named_after_the_mount_that_holds_it_among_several(tmp_path: Path) -> None:
    runbooks, handbook = tmp_path / "ops-runbooks", tmp_path / "eng-handbook"
    _write_page(runbooks, "oncall")
    snippet = _write_page(handbook)
    structure = WikiStructure(
        tmp_path / "local",
        public_dirs=[runbooks, handbook],
        public_dir_labels={str(runbooks): "Runbooks", str(handbook): "Handbook"},
    )

    assert resolve_snippet_kb_name(snippet, structure) == "Handbook"


def test_sources_keep_the_wiki_each_page_came_from(tmp_path: Path) -> None:
    local, handbook = tmp_path / "local", tmp_path / "eng-handbook"
    local_page = _write_page(local, "alpha")
    mounted_page = _write_page(handbook)
    structure = WikiStructure(local, public_dirs=[handbook], public_dir_labels={str(handbook): "Handbook"})
    result = QueryResult(
        question="Q",
        answer="A",
        related_articles=[],
        confidence_score=0.7,
        source_snippets=[local_page, mounted_page],
    )

    sources = build_wiki_query_sources(result, structure=structure)

    assert [(source["kb_name"], source["source_key"]) for source in sources] == [
        (_DEFAULT_NAME, "kb:LLM-Wiki:alpha::L2"),
        ("Handbook", "kb:Handbook:deploys::L2"),
    ]


def test_a_related_page_of_a_mounted_wiki_is_cited_under_that_wiki(tmp_path: Path) -> None:
    handbook = tmp_path / "eng-handbook"
    _write_page(handbook)
    structure = WikiStructure(tmp_path / "local", public_dirs=[handbook], public_dir_labels={str(handbook): "Handbook"})
    result = QueryResult(question="Q", answer="A", related_articles=[_PAGE], confidence_score=0.7)

    sources = build_wiki_query_sources(result, structure=structure)

    assert [(source["kb_name"], source["source_key"]) for source in sources] == [
        ("Handbook", "kb:Handbook:deploys::L2")
    ]
