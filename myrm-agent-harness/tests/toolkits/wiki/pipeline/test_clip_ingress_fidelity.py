"""The clip fidelity gate as ``publish_clip_ingress`` applies it: the raw text is what is stored, the pruned text only
feeds the judgement, and a page with no readable body never reaches the vault."""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path
from unittest.mock import patch

import pytest

from myrm_agent_harness.toolkits.web_fetch.processing.markdown_generator import MarkdownGenerator
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.pipeline.ingress import publish as publish_module
from myrm_agent_harness.toolkits.wiki.pipeline.ingress.clip_fidelity import ClipEvaluation, evaluate_clip_markdown
from myrm_agent_harness.toolkits.wiki.pipeline.ingress.publish import publish_clip_ingress
from myrm_agent_harness.toolkits.wiki.pipeline.ingress.types import (
    ClipAssetInput,
    ClipIngressRequest,
    ClipMode,
    ClipRejectReason,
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


def _files(root: Path) -> set[Path]:
    return {path for path in root.rglob("*") if path.is_file()}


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
