"""Wiki ingress pipeline tests (clip, wikiignore, assets)."""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.toolkits.web_fetch.processing.markdown_generator import MarkdownGenerator
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.pipeline.ingress import publish as publish_module
from myrm_agent_harness.toolkits.wiki.pipeline.ingress.asset_store import (
    rewrite_markdown_asset_refs,
    store_asset_bytes,
    store_clip_assets,
)
from myrm_agent_harness.toolkits.wiki.pipeline.ingress.clip_fidelity import ClipEvaluation, evaluate_clip_markdown
from myrm_agent_harness.toolkits.wiki.pipeline.ingress.publish import (
    publish_clip_ingress,
)
from myrm_agent_harness.toolkits.wiki.pipeline.ingress.types import (
    ClipAssetInput,
    ClipIngressRequest,
    ClipMode,
    ClipRejectReason,
)
from myrm_agent_harness.toolkits.wiki.pipeline.ingress.wikiignore import (
    load_wikiignore_patterns,
    path_matches_wikiignore,
    write_wikiignore_patterns,
)
from tests.toolkits.wiki.pipeline.clip_page_shapes import (
    PAGE_URL,
    article_html,
    docs_home_html,
    function_manual_html,
    link_directory_html,
    portal_html,
    shell_html,
)


@pytest.fixture
def temp_structure(tmp_path) -> WikiStructure:
    structure = WikiStructure(base_dir=tmp_path)
    structure.ensure_structure()
    return structure


def _files(root: Path) -> set[Path]:
    return {path for path in root.rglob("*") if path.is_file()}


def test_path_matches_wikiignore_patterns() -> None:
    patterns = ("drafts/**", "*.tmp", "secret.md")
    assert path_matches_wikiignore("drafts/note.md", patterns)
    assert path_matches_wikiignore("folder/file.tmp", patterns)
    assert path_matches_wikiignore("secret.md", patterns)
    assert not path_matches_wikiignore("notes/ok.md", patterns)


def test_load_and_write_wikiignore(temp_structure: WikiStructure) -> None:
    write_wikiignore_patterns(temp_structure, "drafts/**\n# comment\n*.bak\n")
    loaded = load_wikiignore_patterns(temp_structure)
    assert loaded == ("drafts/**", "*.bak")


def test_scan_folder_respects_wikiignore(temp_structure: WikiStructure, tmp_path) -> None:
    source = tmp_path / "import-src"
    (source / "keep").mkdir(parents=True)
    (source / "drafts").mkdir()
    (source / "keep" / "a.md").write_text("keep", encoding="utf-8")
    (source / "drafts" / "b.md").write_text("skip", encoding="utf-8")

    write_wikiignore_patterns(temp_structure, "drafts/**\n")
    files = temp_structure.scan_folder(source, extensions=[".md"])
    rel_paths = {f.relative_to(source).as_posix() for f in files}
    assert rel_paths == {"keep/a.md"}


def test_store_clip_assets_dedupes_by_url(temp_structure: WikiStructure) -> None:
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
    assets = (
        ClipAssetInput(source_url="https://example.com/a.png", content_type="image/png", data=png),
        ClipAssetInput(source_url="https://example.com/a.png", content_type="image/png", data=png),
    )
    url_map, stats = store_clip_assets(temp_structure, assets)
    assert len(url_map) == 1
    assert stats.stored == 1
    assert stats.skipped == 1


def test_rewrite_markdown_asset_refs(temp_structure: WikiStructure) -> None:
    filename = store_asset_bytes(temp_structure, data=b"img", content_type="image/png")
    assert filename is not None
    md = "![alt](https://example.com/img.png)"
    rewritten = rewrite_markdown_asset_refs(
        md,
        {"https://example.com/img.png": filename},
        raw_relative="clips/2026-08/demo.md",
    )
    assert filename in rewritten
    assert "https://example.com" not in rewritten


@pytest.mark.asyncio
async def test_publish_clip_ingress_writes_raw(temp_structure: WikiStructure) -> None:
    result = await publish_clip_ingress(
        temp_structure,
        ClipIngressRequest(
            source_url="https://example.com/post",
            title="Demo Post",
            clip_mode=ClipMode.FULL_PAGE,
            markdown="# Demo\n\nBody text.",
        ),
    )
    assert result.written is True
    assert result.conflict is False
    raw_path = temp_structure.get_raw_file_path(result.relative_path)
    assert raw_path.is_file()
    content = raw_path.read_text(encoding="utf-8")
    assert "source_url:" in content
    assert "clip_mode: full_page" in content
    assert "# Demo" in content


@pytest.mark.asyncio
async def test_publish_url_markdown_ingress_writes_raw(
    temp_structure: WikiStructure,
) -> None:
    from myrm_agent_harness.toolkits.wiki.pipeline.ingress.publish import (
        publish_url_markdown_ingress,
    )
    from myrm_agent_harness.toolkits.wiki.pipeline.ingress.types import (
        UrlMarkdownIngressRequest,
    )

    result = await publish_url_markdown_ingress(
        temp_structure,
        UrlMarkdownIngressRequest(url="https://example.com/doc"),
        markdown="# Doc\n\nFrom URL ingress.",
    )
    assert result.written is True
    raw_path = temp_structure.get_raw_file_path(result.relative_path)
    assert raw_path.is_file()
    text = raw_path.read_text(encoding="utf-8")
    assert "source_url:" in text
    assert "From URL ingress." in text


@pytest.mark.asyncio
async def test_publish_clip_ingress_conflict_skips(
    temp_structure: WikiStructure,
) -> None:
    rel = "clips/manual/existing.md"
    existing = temp_structure.get_raw_file_path(rel)
    existing.parent.mkdir(parents=True, exist_ok=True)
    existing.write_text("existing", encoding="utf-8")

    result = await publish_clip_ingress(
        temp_structure,
        ClipIngressRequest(
            source_url="https://example.com/x",
            title="Existing",
            clip_mode=ClipMode.SELECTION,
            markdown="# New",
            folder_path="clips/manual",
        ),
    )
    assert result.written is False
    assert result.conflict is True
    assert existing.read_text(encoding="utf-8") == "existing"


@pytest.mark.asyncio
async def test_publish_clip_ingress_html_path(temp_structure: WikiStructure) -> None:
    result = await publish_clip_ingress(
        temp_structure,
        ClipIngressRequest(
            source_url="https://example.com/html",
            title="HTML Ingress",
            clip_mode=ClipMode.FULL_PAGE,
            html="<article><h1>HTML</h1><p>Converted body.</p></article>",
            markdown="",
        ),
    )
    assert result.written is True
    raw_path = temp_structure.get_raw_file_path(result.relative_path)
    content = raw_path.read_text(encoding="utf-8")
    assert "Converted body." in content


@pytest.mark.asyncio
async def test_publish_clip_ingress_redacts_credential(
    temp_structure: WikiStructure,
) -> None:
    secret = "sk-1234567890abcdefghijklmnopqrstuvwxyz1234567890abcd"
    result = await publish_clip_ingress(
        temp_structure,
        ClipIngressRequest(
            source_url="https://example.com/secrets",
            title="Secrets",
            clip_mode=ClipMode.FULL_PAGE,
            markdown=f"# Secrets\n\nOPENAI_API_KEY={secret}\n",
        ),
    )
    assert result.written is True
    assert result.security_blocked is False
    assert result.security_redacted is True
    stored = temp_structure.get_raw_file_path(result.relative_path).read_text(encoding="utf-8")
    assert secret not in stored


@pytest.mark.asyncio
async def test_publish_clip_ingress_default_path_uses_source_url_hash(
    temp_structure: WikiStructure,
) -> None:
    source_url = "https://example.com/hash-path-article"
    result = await publish_clip_ingress(
        temp_structure,
        ClipIngressRequest(
            source_url=source_url,
            title="Any Title",
            clip_mode=ClipMode.FULL_PAGE,
            markdown="# Hash path\n",
        ),
    )
    assert result.written is True
    assert result.relative_path.startswith("clips/")
    assert "/web_" in result.relative_path
    assert result.relative_path.endswith(".md")


@pytest.mark.asyncio
async def test_publish_clip_ingress_reclip_replaces_same_source_url(
    temp_structure: WikiStructure,
) -> None:
    source_url = "https://example.com/reclip-doc"
    first = await publish_clip_ingress(
        temp_structure,
        ClipIngressRequest(
            source_url=source_url,
            title="Living Doc",
            clip_mode=ClipMode.FULL_PAGE,
            markdown="# Version 1\n",
        ),
    )
    assert first.written is True
    rel_path = first.relative_path

    second = await publish_clip_ingress(
        temp_structure,
        ClipIngressRequest(
            source_url=source_url,
            title="Living Doc",
            clip_mode=ClipMode.FULL_PAGE,
            markdown="# Version 2\n",
        ),
    )
    assert second.written is True
    assert second.conflict is False
    assert second.relative_path == rel_path
    content = temp_structure.get_raw_file_path(rel_path).read_text(encoding="utf-8")
    assert "Version 2" in content
    assert "Version 1" not in content


@pytest.mark.asyncio
async def test_publish_clip_ingress_localizes_remote_markdown_images(
    temp_structure: WikiStructure,
) -> None:
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
    mock_response = AsyncMock()
    mock_response.status_code = 200
    mock_response.headers = {"content-type": "image/png"}
    mock_response.content = png

    with patch(
        "myrm_agent_harness.toolkits.wiki.pipeline.ingress.asset_store.secure_get",
        new_callable=AsyncMock,
        return_value=mock_response,
    ):
        result = await publish_clip_ingress(
            temp_structure,
            ClipIngressRequest(
                source_url="https://example.com/article-with-img",
                title="Article With Image",
                clip_mode=ClipMode.FULL_PAGE,
                markdown="![diagram](https://cdn.example.com/diagram.png)\n",
            ),
        )

    assert result.written is True
    content = temp_structure.get_raw_file_path(result.relative_path).read_text(encoding="utf-8")
    assert "wiki/assets/" in content or "../wiki/assets/" in content
    assert "cdn.example.com" not in content


@pytest.mark.asyncio
async def test_publish_clip_ingress_empty_body_is_rejected_and_leaves_no_trace(
    temp_structure: WikiStructure, tmp_path: Path
) -> None:
    before = _files(tmp_path)

    result = await publish_clip_ingress(
        temp_structure,
        ClipIngressRequest(
            source_url="https://example.com/empty-clip",
            title="Empty Clip",
            clip_mode=ClipMode.FULL_PAGE,
            html="   ",
            markdown="",
        ),
    )

    assert result.rejected_reason is ClipRejectReason.EMPTY_BODY
    assert (result.written, result.skipped, result.conflict, result.security_blocked) == (False,) * 4
    assert result.relative_path == ""
    assert _files(tmp_path) == before


@pytest.mark.asyncio
async def test_publish_url_markdown_ingress_handles_folder_and_gate_errors(
    temp_structure: WikiStructure,
) -> None:
    from myrm_agent_harness.toolkits.wiki.pipeline.ingress.publish import publish_url_markdown_ingress
    from myrm_agent_harness.toolkits.wiki.pipeline.ingress.types import UrlMarkdownIngressRequest
    from myrm_agent_harness.toolkits.wiki.pipeline.raw_gate import RawGateError

    first = await publish_url_markdown_ingress(
        temp_structure,
        UrlMarkdownIngressRequest(
            url="https://example.com/doc",
            filename="guide",
            folder_path="refs",
            localize_public_assets=False,
        ),
        markdown="# Guide\n",
    )
    assert first.written is True
    assert first.relative_path == "refs/guide.md"

    conflict = await publish_url_markdown_ingress(
        temp_structure,
        UrlMarkdownIngressRequest(
            url="https://example.com/doc",
            relative_path="refs/guide.md",
            localize_public_assets=False,
        ),
        markdown="# Guide Updated\n",
    )
    assert conflict.written is False
    assert conflict.conflict is True

    with patch(
        "myrm_agent_harness.toolkits.wiki.pipeline.ingress.publish.publish_raw",
        new_callable=AsyncMock,
        side_effect=RawGateError("raw_security_blocked", "blocked"),
    ):
        blocked = await publish_url_markdown_ingress(
            temp_structure,
            UrlMarkdownIngressRequest(
                url="https://example.com/blocked",
                relative_path="refs/blocked.md",
                localize_public_assets=False,
            ),
            markdown="# Secret\n",
        )
    assert blocked.written is False
    assert blocked.security_blocked is True


# --- clip conversion: the raw text is what is stored, the pruned text only feeds the judgement ----------------------

_JUDGE = "myrm_agent_harness.toolkits.wiki.pipeline.ingress.publish.evaluate_clip_markdown"


def _stored_body(structure: WikiStructure, relative_path: str) -> str:
    """The stored clip without its frontmatter."""
    text = structure.get_raw_file_path(relative_path).read_text(encoding="utf-8")
    return text.partition("\n---\n\n")[2]


def _unpruned_conversion(html: str) -> str:
    """What the clip path stored before a pruned text was produced: the unfiltered generator's raw text."""
    return MarkdownGenerator().generate_markdown(html, base_url=PAGE_URL).raw_markdown.strip()


def _clip_request(html: str = "", *, markdown: str = "", mode: ClipMode = ClipMode.FULL_PAGE) -> ClipIngressRequest:
    return ClipIngressRequest(source_url=PAGE_URL, title="Page", clip_mode=mode, html=html, markdown=markdown)


@pytest.mark.asyncio
async def test_full_page_clip_stores_raw_and_the_judgement_reads_the_pruned_text(
    temp_structure: WikiStructure,
) -> None:
    html = article_html()

    with patch(_JUDGE, wraps=evaluate_clip_markdown) as judge:
        result = await publish_clip_ingress(temp_structure, _clip_request(html))

    stored = _stored_body(temp_structure, result.relative_path)
    raw, fit = judge.call_args.args
    assert result.written is True
    assert stored == _unpruned_conversion(html)
    assert raw == stored
    assert fit is not None
    assert len(fit) < len(raw)
    assert "Nav 3" in stored
    assert "Nav 3" not in fit


@pytest.mark.asyncio
async def test_selection_clip_is_not_pruned_and_stores_the_same_text(temp_structure: WikiStructure) -> None:
    html = article_html()

    with patch(_JUDGE, wraps=evaluate_clip_markdown) as judge:
        result = await publish_clip_ingress(temp_structure, _clip_request(html, mode=ClipMode.SELECTION))

    assert judge.call_args.args == (_unpruned_conversion(html), None)
    assert _stored_body(temp_structure, result.relative_path) == _unpruned_conversion(html)


@pytest.mark.asyncio
async def test_caller_supplied_markdown_is_not_pruned_and_is_stored_as_is(temp_structure: WikiStructure) -> None:
    markdown = "# Own\n\nA body the caller already converted, kept exactly as given."

    with patch(_JUDGE, wraps=evaluate_clip_markdown) as judge:
        result = await publish_clip_ingress(temp_structure, _clip_request(article_html(), markdown=markdown))

    assert judge.call_args.args == (markdown, None)
    assert _stored_body(temp_structure, result.relative_path) == markdown


@pytest.mark.asyncio
@pytest.mark.parametrize(("limit_delta", "pruned"), [(0, True), (-1, False)])
async def test_prune_limit_counts_utf8_bytes_and_unpruned_pages_store_the_same_text(
    temp_structure: WikiStructure, monkeypatch: pytest.MonkeyPatch, limit_delta: int, pruned: bool
) -> None:
    html = f"<article><p>{'中文正文内容' * 20}</p></article>"
    size = len(html.encode("utf-8"))
    assert size > len(html)
    monkeypatch.setattr(publish_module, "PRUNE_MAX_HTML_BYTES", size + limit_delta)

    with patch(_JUDGE, wraps=evaluate_clip_markdown) as judge:
        result = await publish_clip_ingress(temp_structure, _clip_request(html))

    assert (judge.call_args.args[1] is not None) is pruned
    assert _stored_body(temp_structure, result.relative_path) == _unpruned_conversion(html)


@pytest.mark.asyncio
async def test_conversion_and_judgement_run_off_the_event_loop(temp_structure: WikiStructure) -> None:
    loop_thread = threading.get_ident()
    ran_on: dict[str, int] = {}
    convert = publish_module._html_to_markdown

    def spy_convert(html: str, *, base_url: str, full_page: bool) -> tuple[str, str | None]:
        ran_on["convert"] = threading.get_ident()
        return convert(html, base_url=base_url, full_page=full_page)

    def spy_judge(raw: str, fit: str | None) -> ClipEvaluation:
        ran_on["judge"] = threading.get_ident()
        return evaluate_clip_markdown(raw, fit)

    with patch.object(publish_module, "_html_to_markdown", spy_convert), patch(_JUDGE, spy_judge):
        await publish_clip_ingress(temp_structure, _clip_request(article_html()))

    assert set(ran_on) == {"convert", "judge"}
    assert loop_thread not in ran_on.values()


# --- clip rejection: empty pages and pure navigation pages never reach the vault ------------------------------------

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


@pytest.mark.asyncio
async def test_portal_page_is_rejected_as_navigation_only_and_leaves_no_trace(
    temp_structure: WikiStructure, tmp_path: Path
) -> None:
    before = _files(tmp_path)
    request = ClipIngressRequest(
        source_url=PAGE_URL,
        title="Portal",
        clip_mode=ClipMode.FULL_PAGE,
        html=portal_html(),
        assets=(ClipAssetInput(source_url="https://example.test/logo.png", content_type="image/png", data=_PNG),),
    )

    result = await publish_clip_ingress(temp_structure, request)

    assert result.rejected_reason is ClipRejectReason.NAVIGATION_ONLY
    assert (result.written, result.conflict, result.security_blocked) == (False, False, False)
    assert result.asset_stats.stored == 0
    assert _files(tmp_path) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [ClipMode.FULL_PAGE, ClipMode.SELECTION])
@pytest.mark.parametrize(("html", "markdown"), [("", ""), ("  \n\t", " \n"), (shell_html(), "")])
async def test_empty_clip_is_rejected_for_every_mode_and_source(
    temp_structure: WikiStructure, tmp_path: Path, mode: ClipMode, html: str, markdown: str
) -> None:
    before = _files(tmp_path)

    result = await publish_clip_ingress(temp_structure, _clip_request(html, markdown=markdown, mode=mode))

    assert result.rejected_reason is ClipRejectReason.EMPTY_BODY
    assert result.written is False
    assert _files(tmp_path) == before


@pytest.mark.asyncio
async def test_portal_html_clipped_as_a_selection_is_kept(temp_structure: WikiStructure) -> None:
    result = await publish_clip_ingress(temp_structure, _clip_request(portal_html(), mode=ClipMode.SELECTION))

    assert result.rejected_reason is None
    assert result.written is True
    assert temp_structure.get_raw_file_path(result.relative_path).is_file()


@pytest.mark.asyncio
async def test_a_page_refused_before_it_loaded_is_written_when_clipped_again_once_it_has(
    temp_structure: WikiStructure, tmp_path: Path
) -> None:
    before = _files(tmp_path)

    refused = await publish_clip_ingress(temp_structure, _clip_request(shell_html()))
    assert refused.rejected_reason is ClipRejectReason.EMPTY_BODY
    assert _files(tmp_path) == before

    loaded = await publish_clip_ingress(temp_structure, _clip_request(article_html()))

    assert loaded.rejected_reason is None
    assert loaded.written is True
    assert _stored_body(temp_structure, loaded.relative_path) == _unpruned_conversion(article_html())


@pytest.mark.asyncio
async def test_a_refused_reclip_leaves_the_version_clipped_earlier_untouched(
    temp_structure: WikiStructure, tmp_path: Path
) -> None:
    first = await publish_clip_ingress(temp_structure, _clip_request(article_html()))
    earlier = temp_structure.get_raw_file_path(first.relative_path).read_text(encoding="utf-8")
    before = _files(tmp_path)

    refused = await publish_clip_ingress(temp_structure, _clip_request(shell_html()))

    assert refused.rejected_reason is ClipRejectReason.EMPTY_BODY
    assert refused.superseded is False
    assert _files(tmp_path) == before
    assert temp_structure.get_raw_file_path(first.relative_path).read_text(encoding="utf-8") == earlier


@pytest.mark.asyncio
async def test_link_heavy_caller_supplied_markdown_is_kept(temp_structure: WikiStructure) -> None:
    menu = "\n".join(f"- [Channel {i}](https://example.test/channel/{i})" for i in range(40))

    result = await publish_clip_ingress(temp_structure, _clip_request(markdown=f"{menu}\n\nOne closing line of prose."))

    assert result.rejected_reason is None
    assert result.written is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "html",
    [function_manual_html(), docs_home_html(), link_directory_html(), article_html()],
    ids=["function_manual", "docs_home", "link_directory", "article"],
)
async def test_full_page_clip_of_legitimate_pages_is_written(temp_structure: WikiStructure, html: str) -> None:
    result = await publish_clip_ingress(temp_structure, _clip_request(html))

    assert result.rejected_reason is None
    assert result.written is True
    assert _stored_body(temp_structure, result.relative_path) == _unpruned_conversion(html)


_JUDGED = re.compile(r"Clip judged: verdict=(\S+) link_share=(\d\.\d{3}) retention=(\S+)")


def _judgements(caplog: pytest.LogCaptureFixture) -> list[tuple[str, ...]]:
    return [m.groups() for record in caplog.records if (m := _JUDGED.fullmatch(record.getMessage()))]


@pytest.mark.asyncio
async def test_every_full_page_judgement_is_logged_with_its_signals(
    temp_structure: WikiStructure, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=publish_module.__name__)

    await publish_clip_ingress(temp_structure, _clip_request(portal_html()))
    await publish_clip_ingress(temp_structure, _clip_request(docs_home_html()))
    await publish_clip_ingress(temp_structure, _clip_request(shell_html()))
    await publish_clip_ingress(temp_structure, _clip_request(markdown="# Own\n\nA caller-supplied body."))

    verdicts = [(verdict, retention) for verdict, _, retention in _judgements(caplog)]
    assert verdicts == [
        ("navigation_only", "0.000"),
        ("accepted", "1.000"),
        ("empty_body", "n/a"),
        ("accepted", "n/a"),
    ]
    assert 0.57 <= float(_judgements(caplog)[0][1]) <= 0.78


@pytest.mark.asyncio
async def test_selection_clips_are_not_logged_as_judgements(
    temp_structure: WikiStructure, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=publish_module.__name__)

    await publish_clip_ingress(temp_structure, _clip_request(portal_html(), mode=ClipMode.SELECTION))

    assert _judgements(caplog) == []
