"""Wiki source loading: the real text of a page or a file, or a reason it has none — never invented content."""

from __future__ import annotations

import codecs
import tracemalloc
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.web_fetch.engine import FetchEngine
from myrm_agent_harness.toolkits.web_fetch.fetchers.http_fetcher import HttpFetcher
from myrm_agent_harness.toolkits.wiki import source_loader
from myrm_agent_harness.toolkits.wiki.ingest_chunking import IngestTooLargeError
from myrm_agent_harness.toolkits.wiki.source_loader import (
    SourceLoadError,
    fetch_url_markdown,
    read_local_file,
)
from tests.support.minimal_pdf import minimal_pdf_bytes
from tests.toolkits.browser._redirect_servers import page, redirect, serve

_ENGINE = "myrm_agent_harness.toolkits.web_fetch.web_fetch_tools"
_GET_PARSER = "myrm_agent_harness.toolkits.file_parsers.get_parser"
_HEAD_ONLY_LIMIT_BYTES = 4 * 1024 * 1024
_REPLACEMENT = "\ufffd"
_GBK_NOTES = (
    "知识库编译流程会先读取原始资料，再由模型提炼要点并写入对应的页面。\n"
    "如果资料的编码无法确认，系统宁可明确拒绝，也不会把乱码写进知识库。\n"
    "每个页面都会记录来源，方便之后回溯和复核。\n"
)


def _engine_answering(doc: MagicMock | None) -> MagicMock:
    engine = MagicMock()
    engine.crawl = AsyncMock(return_value=doc)
    return engine


@pytest.fixture
async def real_engine() -> AsyncIterator[FetchEngine]:
    engine = FetchEngine()
    yield engine
    await engine.shutdown()


class TestFetchUrlMarkdown:
    async def test_returns_the_page_markdown(self) -> None:
        engine = _engine_answering(MagicMock(page_content="# YouTube Video\n\nTranscript content here"))

        with patch(_ENGINE, engine):
            result = await fetch_url_markdown("https://www.youtube.com/watch?v=abc123")

        engine.crawl.assert_awaited_once_with("https://www.youtube.com/watch?v=abc123")
        assert result == "# YouTube Video\n\nTranscript content here"

    @pytest.mark.parametrize("page_content", ["", "  \n\t "])
    async def test_blank_page_is_an_error(self, page_content: str) -> None:
        engine = _engine_answering(MagicMock(page_content=page_content))

        with patch(_ENGINE, engine), pytest.raises(SourceLoadError, match="No readable content"):
            await fetch_url_markdown("https://example.com/empty")

    async def test_missing_document_is_an_error(self) -> None:
        with patch(_ENGINE, _engine_answering(None)), pytest.raises(SourceLoadError, match=r"example\.com/blocked"):
            await fetch_url_markdown("https://example.com/blocked")

    @pytest.mark.parametrize(
        ("failure", "cause"),
        [
            pytest.param(
                ("needs_login", "Redirected to a sign-in page (/login)"),
                ": the page requires signing in",
                id="sign-in-wall-names-its-cause",
            ),
            pytest.param(("blocked", "HTTP 403"), "", id="blocked-says-no-more-than-before"),
            pytest.param(None, "", id="no-failure-remembered"),
        ],
    )
    async def test_missing_document_names_a_sign_in_wall_and_nothing_else(
        self, failure: tuple[str, str] | None, cause: str
    ) -> None:
        engine = _engine_answering(None)
        engine.get_failure_reason = MagicMock(return_value=failure)

        with patch(_ENGINE, engine), pytest.raises(SourceLoadError) as raised:
            await fetch_url_markdown("https://example.com/members")

        assert str(raised.value) == f"No readable content could be fetched from https://example.com/members{cause}"

    async def test_redirect_to_a_sign_in_page_is_reported_as_the_cause(self) -> None:
        """A real redirect to ``/login`` through the real engine: the form is not ingested as the page."""
        engine = FetchEngine(allow_private_networks=True)
        try:
            with (
                serve({"/members": redirect("/login"), "/login": page("Sign in to continue")}) as site,
                patch(_ENGINE, engine),
                pytest.raises(SourceLoadError, match=r"/members: the page requires signing in$"),
            ):
                await fetch_url_markdown(site.url("/members"))
        finally:
            await engine.shutdown()

    async def test_unexpected_engine_failure_propagates(self) -> None:
        engine = MagicMock()
        engine.crawl = AsyncMock(side_effect=RuntimeError("engine unavailable"))

        with patch(_ENGINE, engine), pytest.raises(RuntimeError, match="engine unavailable"):
            await fetch_url_markdown("https://example.com/article")

    @pytest.mark.parametrize(
        "url",
        [
            "http://169.254.169.254/latest/meta-data/",
            "http://127.0.0.1:9/",
            "http://[::1]:9/",
            "http://10.0.0.1/",
        ],
    )
    async def test_private_target_is_blocked_before_any_request(self, real_engine: FetchEngine, url: str) -> None:
        """The loader has no fetch path of its own: the engine's SSRF gate is the only way to a URL."""
        with (
            patch(_ENGINE, real_engine),
            patch.object(HttpFetcher, "fetch", new_callable=AsyncMock) as http_fetch,
            pytest.raises(SourceLoadError, match="No readable content"),
        ):
            await fetch_url_markdown(url)

        http_fetch.assert_not_awaited()


class TestReadLocalFile:
    async def test_utf8_text_of_an_unsupported_extension_is_read(self, tmp_path: Path) -> None:
        path = tmp_path / "server.log"
        path.write_text("启动完成\nready", encoding="utf-8")

        assert await read_local_file(path) == "启动完成\nready"

    async def test_utf8_bom_is_dropped(self, tmp_path: Path) -> None:
        path = tmp_path / "settings.toml"
        path.write_bytes(b"\xef\xbb\xbfname = 1\n")

        assert await read_local_file(path) == "name = 1\n"

    async def test_supported_format_goes_through_its_parser(self, tmp_path: Path) -> None:
        path = tmp_path / "table.csv"
        path.write_text("a,b\n1,2\n", encoding="utf-8")

        assert await read_local_file(path) == "| a | b |\n| --- | --- |\n| 1 | 2 |"

    async def test_real_pdf_is_read_through_the_default_parser(self, tmp_path: Path) -> None:
        """Nothing is mocked: a real PDF goes through the parser registry to its text."""
        path = tmp_path / "contract.pdf"
        path.write_bytes(minimal_pdf_bytes("Wiki ingest contract terms"))

        assert "Wiki ingest contract terms" in await read_local_file(path)

    async def test_parser_that_finds_no_text_is_an_error(self, tmp_path: Path) -> None:
        path = tmp_path / "scan.pdf"
        path.write_bytes(b"%PDF-1.4")
        parser = MagicMock()
        parser.parse = AsyncMock(return_value="  \n")

        with patch(_GET_PARSER, return_value=parser), pytest.raises(SourceLoadError, match="found no text"):
            await read_local_file(path)

    @pytest.mark.parametrize(
        ("name", "content"),
        [
            ("setup.exe", b"MZ\x90\x00" + bytes(range(256)) * 8),
            ("blob.dat", bytes(range(32)) * 16),
        ],
    )
    async def test_binary_file_is_refused(self, tmp_path: Path, name: str, content: bytes) -> None:
        path = tmp_path / name
        path.write_bytes(content)

        with pytest.raises(SourceLoadError, match="binary file"):
            await read_local_file(path)

    async def test_archive_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "bundle.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("a.txt", "hello")

        with pytest.raises(SourceLoadError, match="binary file"):
            await read_local_file(path)

    @pytest.mark.parametrize("name", ["legacy.log", "legacy.txt", "legacy.csv"])
    async def test_text_in_a_legacy_encoding_is_read_exactly(self, tmp_path: Path, name: str) -> None:
        """GBK is what Chinese Windows tools write; the unsupported-extension and the parser paths read it the same."""
        path = tmp_path / name
        path.write_bytes(_GBK_NOTES.encode("gbk"))

        text = await read_local_file(path)

        assert "知识库编译流程会先读取原始资料" in text
        assert _REPLACEMENT not in text

    async def test_utf16_with_a_byte_order_mark_is_read(self, tmp_path: Path) -> None:
        path = tmp_path / "export.log"
        path.write_bytes(codecs.BOM_UTF16_LE + _GBK_NOTES.encode("utf-16-le"))

        assert await read_local_file(path) == _GBK_NOTES

    @pytest.mark.parametrize("name", ["legacy.log", "legacy.txt"])
    async def test_text_whose_encoding_cannot_be_identified_is_refused(self, tmp_path: Path, name: str) -> None:
        """Decoding GBK as UTF-8 with replacement characters would put garbage into the knowledge base."""
        path = tmp_path / name
        path.write_bytes("你好，世界".encode("gbk"))

        with pytest.raises(
            SourceLoadError, match=rf"{name} is not UTF-8 text and its encoding could not be identified"
        ):
            await read_local_file(path)

    @pytest.mark.parametrize("content", [b"", b"  \n\t\n"])
    async def test_file_without_text_is_refused(self, tmp_path: Path, content: bytes) -> None:
        path = tmp_path / "blank.log"
        path.write_bytes(content)

        with pytest.raises(SourceLoadError, match="is empty"):
            await read_local_file(path)

    async def test_directory_is_refused_whatever_its_name(self, tmp_path: Path) -> None:
        folder = tmp_path / "notes.pdf"
        folder.mkdir()

        with pytest.raises(SourceLoadError, match="not a regular file"):
            await read_local_file(folder)

    async def test_missing_file_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(SourceLoadError, match="not a regular file"):
            await read_local_file(tmp_path / "gone.log")

    async def test_unreadable_file_is_refused_without_operating_system_detail(self, tmp_path: Path) -> None:
        path = tmp_path / "locked.log"
        path.write_text("secret", encoding="utf-8")

        with (
            patch.object(Path, "open", side_effect=PermissionError("denied")),
            pytest.raises(SourceLoadError, match=r"locked\.log could not be read") as raised,
        ):
            await read_local_file(path)

        assert "denied" not in str(raised.value)
        assert isinstance(raised.value.__cause__, PermissionError)

    async def test_binary_verdict_reads_only_the_head_of_a_large_file(self, tmp_path: Path) -> None:
        """A 64 MiB binary file is refused from its first bytes without being loaded into memory."""
        path = tmp_path / "blob.dat"
        with path.open("wb") as handle:
            handle.truncate(64 * 1024 * 1024)

        tracemalloc.start()
        try:
            with pytest.raises(SourceLoadError, match="binary file"):
                await read_local_file(path)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        assert peak < _HEAD_ONLY_LIMIT_BYTES

    async def test_text_file_too_large_for_one_ingest_is_refused_without_being_loaded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A text file beyond the limit is refused after reading the limit and one byte more, never in full."""
        limit = 1024 * 1024
        monkeypatch.setattr(source_loader, "_MAX_TEXT_FILE_BYTES", limit)
        path = tmp_path / "huge.log"
        path.write_text("a line of server output\n" * (16 * limit // 24), encoding="utf-8")

        tracemalloc.start()
        try:
            with pytest.raises(IngestTooLargeError, match="split it into parts"):
                await read_local_file(path)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        assert peak < 4 * limit

    async def test_text_file_of_exactly_the_limit_is_read(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        limit = 4096
        monkeypatch.setattr(source_loader, "_MAX_TEXT_FILE_BYTES", limit)
        path = tmp_path / "edge.log"
        path.write_text("x" * limit, encoding="utf-8")

        assert await read_local_file(path) == "x" * limit

        path.write_text("x" * (limit + 1), encoding="utf-8")
        with pytest.raises(IngestTooLargeError):
            await read_local_file(path)
