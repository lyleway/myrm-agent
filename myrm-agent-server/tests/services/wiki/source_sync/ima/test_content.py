"""Item resolution: which stack handles each ima media type, and how lossy outcomes are named."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from myrm_agent_harness.toolkits.web_fetch import web_fetch_tools
from myrm_agent_harness.toolkits.web_fetch.engine import FetchEngine
from myrm_agent_harness.toolkits.web_fetch.extractors import WEIXIN_BODY_TRUNCATED_MARKER
from myrm_agent_harness.toolkits.wiki import WikiStructure

from app.services.wiki.source_sync.ima import content as content_module
from app.services.wiki.source_sync.ima.content import (
    ImaContent,
    ImaDuplicate,
    ImaUnsupported,
    ResolvedItem,
    render_document,
    resolve_kb_item,
    resolve_note,
)
from app.services.wiki.source_sync.ima.errors import ImaNeedsLoginError, ImaPageUnavailableError
from app.services.wiki.source_sync.ima.ledger import LedgerRow
from app.services.wiki.source_sync.ima.models import ImaMediaInfo
from tests.support.loopback_origin import LoopbackOrigin, Route, page, redirect

from .support import FakeIma, as_client

WEB_URL = "https://mp.weixin.qq.com/s/abc"
COS_URL = "https://b.cos.ap-guangzhou.myqcloud.com/f"
SIGN_IN_PATH = "/login?next=%2Fmembers%2Freport"
SIGN_IN_FORM = "<html><head><title>Sign in</title></head><body><form action='/session'>Sign in to continue</form></body></html>"


def row(title: str = "Doc", media_type: int | None = 7) -> LedgerRow:
    return LedgerRow(
        item_key="kb_abc123def456",
        container_id="kb1",
        container_name="Lib",
        remote_id="m1",
        title=title,
        folder_path="Sub",
        media_type=media_type,
        remote_version="m1",
        synced_version="",
        status="pending",
        fidelity="",
        fidelity_notes=(),
        raw_path="",
        attempts=0,
        error_kind="",
    )


async def covered(_note_id: str) -> bool:
    return False


async def _resolve(
    fake: FakeIma, tmp_path: Path, *, item: LedgerRow | None = None, note_covered: Callable[[str], Awaitable[bool]] = covered
) -> ResolvedItem:
    return await resolve_kb_item(
        as_client(fake),
        item or row(),
        structure=WikiStructure(base_dir=tmp_path),
        raw_relative="ima/Lib/Doc-abc123de.md",
        note_covered=note_covered,
    )


def test_render_document_is_deterministic_and_carries_provenance() -> None:
    body = ImaContent(body="text", lossy=("layout_flattened",), source_url="https://x/y", type_label="note")
    first = render_document(row=row(), content=body, modified="2024-01-02")
    assert first == render_document(row=row(), content=body, modified="2024-01-02")
    assert 'source: "ima"' in first and 'ima_container: "Lib"' in first and 'fidelity: "partial"' in first
    assert 'fidelity_notes: "layout_flattened"' in first and 'source_url: "https://x/y"' in first
    assert 'modified: "2024-01-02"' in first
    assert "# Doc\n\ntext" in first


def test_render_document_does_not_repeat_an_existing_heading() -> None:
    rendered = render_document(row=row(), content=ImaContent(body="# Own heading\n\nbody"))
    assert rendered.count("# ") == 1
    assert 'fidelity: "full"' in rendered


def test_render_document_keeps_remote_titles_inside_their_frontmatter_field() -> None:
    hostile = row(title='Plan"\nsource: forged\n---\n# injected')
    rendered = render_document(row=hostile, content=ImaContent(body="text", source_url="https://x/y\nkey: value"))

    frontmatter, _, body = rendered.removeprefix("---\n").partition("\n---\n")
    assert yaml.safe_load(frontmatter)["source"] == "ima"
    assert set(yaml.safe_load(frontmatter)) == {
        "source",
        "title",
        "external_id",
        "ima_container",
        "ima_folder",
        "fidelity",
        "source_url",
    }
    assert body.startswith("# Plan")


async def test_unknown_media_type_is_unsupported(tmp_path: Path) -> None:
    fake = FakeIma(media={"m1": ImaMediaInfo(media_type=None, url="", headers={}, note_id="")})
    assert await _resolve(fake, tmp_path, item=row(media_type=None)) == ImaUnsupported("unsupported_type")


async def test_audio_and_video_are_unsupported(tmp_path: Path) -> None:
    fake = FakeIma(media={"m1": ImaMediaInfo(media_type=15, url=COS_URL, headers={}, note_id="")})
    assert await _resolve(fake, tmp_path) == ImaUnsupported("unsupported_type")


async def test_document_without_download_url_is_unsupported(tmp_path: Path) -> None:
    fake = FakeIma(media={"m1": ImaMediaInfo(media_type=7, url="", headers={}, note_id="")})
    assert await _resolve(fake, tmp_path) == ImaUnsupported("no_download_url")


async def test_note_already_covered_is_a_duplicate_and_otherwise_its_text_is_the_baseline(tmp_path: Path) -> None:
    fake = FakeIma(media={"m1": ImaMediaInfo(media_type=11, url="", headers={}, note_id="n1")}, note_text={"n1": "note words"})

    async def is_covered(_note_id: str) -> bool:
        return True

    assert isinstance(await _resolve(fake, tmp_path, note_covered=is_covered), ImaDuplicate)
    resolved = await _resolve(fake, tmp_path)
    assert resolved == ImaContent(body="note words", type_label="note")


async def test_empty_note_is_unsupported() -> None:
    assert await resolve_note(as_client(FakeIma(note_text={"n1": ""})), "n1") == ImaUnsupported("no_text")


async def test_note_without_an_id_has_nothing_to_read(tmp_path: Path) -> None:
    fake = FakeIma(media={"m1": ImaMediaInfo(media_type=11, url="", headers={}, note_id="")})
    assert await _resolve(fake, tmp_path, item=row(media_type=11)) == ImaUnsupported("no_download_url")


async def test_saved_web_page_goes_through_web_fetch_and_flags_truncation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fetched: list[tuple[str, bool]] = []

    async def crawl(url: str, *, allow_escalation: bool) -> SimpleNamespace:
        fetched.append((url, allow_escalation))
        return SimpleNamespace(page_content=f"article body\n\n{WEIXIN_BODY_TRUNCATED_MARKER}")

    monkeypatch.setattr(web_fetch_tools, "crawl", crawl)
    fake = FakeIma(media={"m1": ImaMediaInfo(media_type=6, url=WEB_URL, headers={}, note_id="")})

    resolved = await _resolve(fake, tmp_path, item=row(media_type=6))

    assert isinstance(resolved, ImaContent)
    assert fetched == [(WEB_URL, False)]
    assert resolved.source_url == WEB_URL and "body_truncated" in resolved.lossy and resolved.type_label == "wechat"


async def test_unreachable_web_page_is_retryable_not_unsupported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def crawl(url: str, *, allow_escalation: bool) -> None:
        return None

    monkeypatch.setattr(web_fetch_tools, "crawl", crawl)
    fake = FakeIma(media={"m1": ImaMediaInfo(media_type=2, url=WEB_URL, headers={}, note_id="")})

    with pytest.raises(ImaPageUnavailableError) as raised:
        await _resolve(fake, tmp_path, item=row(media_type=2))

    assert type(raised.value) is ImaPageUnavailableError and raised.value.kind == "page_unavailable"


@pytest.mark.parametrize(
    ("routes", "error_type", "kind"),
    [
        pytest.param(
            # The loopback origin routes on the whole request target, so the sign-in page is registered with its query.
            {"/members/report": redirect(SIGN_IN_PATH), SIGN_IN_PATH: page(SIGN_IN_FORM)},
            ImaNeedsLoginError,
            "needs_login",
            id="redirected-to-a-sign-in-page",
        ),
        pytest.param({"/members/report": page("Unauthorized", status=401)}, ImaNeedsLoginError, "needs_login", id="http-401"),
        pytest.param(
            {"/members/report": page("Not found", status=404)}, ImaPageUnavailableError, "page_unavailable", id="http-404"
        ),
    ],
)
async def test_a_page_behind_a_sign_in_is_named_apart_from_a_page_that_cannot_be_opened(
    tmp_path: Path,
    loopback_web: LoopbackOrigin,
    routes: dict[str, Route],
    error_type: type[ImaPageUnavailableError],
    kind: str,
) -> None:
    loopback_web.routes.update(routes)
    fake = FakeIma(media={"m1": ImaMediaInfo(media_type=2, url=loopback_web.url("/members/report"), headers={}, note_id="")})

    with pytest.raises(ImaPageUnavailableError) as raised:
        await _resolve(fake, tmp_path, item=row(media_type=2))

    assert type(raised.value) is error_type and raised.value.kind == kind
    if error_type is ImaNeedsLoginError:
        assert "requires signing in" in str(raised.value)


async def test_a_page_that_opened_empty_is_not_blamed_on_a_sign_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A sign-in remembered for the address explains a failed fetch only; this page was fetched and held no text."""

    async def crawl(url: str, *, allow_escalation: bool) -> SimpleNamespace:
        return SimpleNamespace(page_content="  \n")

    def remembered_sign_in(url: str) -> tuple[str, str]:
        return "needs_login", "Redirected to a sign-in page (/login)"

    monkeypatch.setattr(web_fetch_tools, "crawl", crawl)
    monkeypatch.setattr(web_fetch_tools, "get_failure_reason", remembered_sign_in)
    fake = FakeIma(media={"m1": ImaMediaInfo(media_type=2, url=WEB_URL, headers={}, note_id="")})

    with pytest.raises(ImaPageUnavailableError) as raised:
        await _resolve(fake, tmp_path, item=row(media_type=2))

    assert type(raised.value) is ImaPageUnavailableError


async def test_a_fetch_that_never_ends_stays_unavailable_even_with_a_sign_in_on_record(
    tmp_path: Path, loopback_web: LoopbackOrigin, loopback_engine: FetchEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The engine's memory of a sign-in explains a fetch that failed; one that never ended has no reason to read."""
    loopback_web.routes["/members/report"] = page("Unauthorized", status=401)
    url = loopback_web.url("/members/report")
    engine = loopback_engine
    assert await engine.crawl(url, allow_escalation=False) is None
    remembered = engine.get_failure_reason(url)
    assert remembered is not None and remembered[0] == "needs_login"

    async def never_ends(_url: str, *, allow_escalation: bool) -> None:
        await asyncio.sleep(3600)

    monkeypatch.setattr(engine, "crawl", never_ends)
    monkeypatch.setattr(content_module, "WEB_FETCH_TIMEOUT_S", 0.01)
    fake = FakeIma(media={"m1": ImaMediaInfo(media_type=2, url=url, headers={}, note_id="")})

    with pytest.raises(ImaPageUnavailableError) as raised:
        await _resolve(fake, tmp_path, item=row(media_type=2))

    assert type(raised.value) is ImaPageUnavailableError and "timed out" in str(raised.value)


async def test_web_snapshot_with_signed_headers_is_downloaded_as_html(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def download(url: str, headers: dict[str, str]) -> bytes:
        assert headers == {"Authorization": "sig"}
        return b"<html><body><h1>Snapshot</h1></body></html>"

    async def to_markdown(html: str, *, base_url: str) -> str:
        return "# Snapshot\n\n![chart](https://cdn.example.com/c.png)"

    async def keep_images(structure: object, body: str, *, base_url: str, raw_relative: str) -> tuple[str, int]:
        return body, 0

    monkeypatch.setattr(content_module, "download_media", download)
    monkeypatch.setattr(content_module, "_html_to_markdown", to_markdown)
    monkeypatch.setattr(content_module, "localize_public_markdown_images", keep_images)
    fake = FakeIma(media={"m1": ImaMediaInfo(media_type=6, url=COS_URL, headers={"Authorization": "sig"}, note_id="")})

    resolved = await _resolve(fake, tmp_path, item=row(media_type=6))

    assert isinstance(resolved, ImaContent)
    assert "Snapshot" in resolved.body and resolved.lossy == ("images_remote",)


def _serve_html_file(monkeypatch: pytest.MonkeyPatch, html: bytes) -> FakeIma:
    async def download(url: str, headers: dict[str, str]) -> bytes:
        return html

    monkeypatch.setattr(content_module, "download_media", download)
    return FakeIma(media={"m1": ImaMediaInfo(media_type=20, url=COS_URL, headers={}, note_id="")})


async def test_a_saved_html_file_is_read_as_markdown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _serve_html_file(monkeypatch, b"<html><body><h1>Title</h1><p>Some <b>bold</b> words.</p></body></html>")

    resolved = await _resolve(fake, tmp_path, item=row(media_type=20))

    assert isinstance(resolved, ImaContent) and resolved.type_label == "html"
    assert resolved.body.startswith("# Title") and "**bold**" in resolved.body


async def test_a_saved_html_file_without_text_is_unsupported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _serve_html_file(monkeypatch, b"<html><body></body></html>")

    assert await _resolve(fake, tmp_path, item=row(media_type=20)) == ImaUnsupported("no_text")


async def test_pdf_text_is_marked_layout_flattened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def download(url: str, headers: dict[str, str]) -> bytes:
        return b"%PDF"

    async def convert(data: bytes, **kwargs: object) -> str:
        assert kwargs["filename"] == "Doc.pdf"
        return "pdf text"

    monkeypatch.setattr(content_module, "download_media", download)
    monkeypatch.setattr(content_module, "bytes_to_wiki_markdown", convert)
    fake = FakeIma(media={"m1": ImaMediaInfo(media_type=1, url=COS_URL, headers={}, note_id="")})

    resolved = await _resolve(fake, tmp_path, item=row(media_type=1))

    assert resolved == ImaContent(body="pdf text", lossy=("layout_flattened",), type_label="pdf")


async def test_document_that_converts_to_nothing_is_unsupported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def download(url: str, headers: dict[str, str]) -> bytes:
        return b"scan"

    async def convert(data: bytes, **kwargs: object) -> str:
        return ""

    monkeypatch.setattr(content_module, "download_media", download)
    monkeypatch.setattr(content_module, "bytes_to_wiki_markdown", convert)
    fake = FakeIma(media={"m1": ImaMediaInfo(media_type=1, url=COS_URL, headers={}, note_id="")})

    assert await _resolve(fake, tmp_path, item=row(media_type=1)) == ImaUnsupported("no_text")
