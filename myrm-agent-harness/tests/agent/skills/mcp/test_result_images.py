"""What a script receives for a picture an MCP tool returns: a file it can name, never the pixels."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from typing import cast

import pytest

from myrm_agent_harness.agent.skills.mcp import result_images
from myrm_agent_harness.agent.skills.mcp.result_images import MAX_IMAGES_PER_RESULT, ResultImageStore, images_dir
from myrm_agent_harness.toolkits.code_execution.executors.base import CodeExecutor

PNG = b"\x89PNG\r\n\x1a\n" + b"pixels-of-a-chart" * 8
JPEG = b"\xff\xd8\xff\xe0" + b"jfif-pixels" * 8
GIF = b"GIF89a" + b"frames" * 8
WEBP = b"RIFF\x24\x00\x00\x00WEBP" + b"VP8 pixels" * 4
BMP = b"BM" + b"\x00" * 40

DIR = ".context/abc/mcp_images"


class Disk:
    """The executor's file API over a dict: what was written where, in order."""

    def __init__(self, refusal: Exception | None = None) -> None:
        self.files: dict[str, bytes] = {}
        self.writes: list[str] = []
        self._refusal = refusal

    async def write_file_bytes(self, path: str, content: bytes) -> None:
        if self._refusal is not None:
            raise self._refusal
        self.writes.append(path)
        self.files[path] = content


def _store(disk: Disk) -> ResultImageStore:
    return ResultImageStore(cast("CodeExecutor", disk), DIR)


def _block(data: bytes, mime: str = "image/png", key: str = "base64") -> dict[str, object]:
    return {"type": "image", key: base64.b64encode(data).decode("ascii"), "mime_type": mime}


def _path(data: bytes, ext: str) -> str:
    return f"{DIR}/{hashlib.sha256(data).hexdigest()[:16]}.{ext}"


def _reference(data: bytes, ext: str, mime: str) -> dict[str, object]:
    return {"type": "image", "path": _path(data, ext), "mime_type": mime, "bytes": len(data)}


def _note(reason: str) -> dict[str, object]:
    return {"type": "text", "text": f"[picture not kept: {reason}]"}


class TestSavingAPicture:
    @pytest.mark.asyncio
    async def test_a_picture_becomes_a_reference_to_the_file_it_was_saved_in(self) -> None:
        disk = Disk()
        text = {"type": "text", "text": "Screenshot taken"}

        result = await _store(disk).externalize([text, _block(PNG)])

        assert result == [text, _reference(PNG, "png", "image/png")]
        assert disk.files == {_path(PNG, "png"): PNG}
        assert "base64" not in repr(result)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("data", "ext", "mime"),
        [
            (PNG, "png", "image/png"),
            (JPEG, "jpg", "image/jpeg"),
            (GIF, "gif", "image/gif"),
            (WEBP, "webp", "image/webp"),
        ],
    )
    async def test_every_format_a_vision_model_takes_is_kept(self, data: bytes, ext: str, mime: str) -> None:
        disk = Disk()

        result = await _store(disk).externalize([_block(data, mime)])

        assert result == [_reference(data, ext, mime)]
        assert disk.files == {_path(data, ext): data}

    @pytest.mark.asyncio
    async def test_the_type_a_server_declares_is_not_trusted(self) -> None:
        disk = Disk()

        result = await _store(disk).externalize([_block(JPEG, "image/png"), _block(PNG, "image/jpeg")])

        assert result == [_reference(JPEG, "jpg", "image/jpeg"), _reference(PNG, "png", "image/png")]

    @pytest.mark.asyncio
    async def test_the_data_key_holds_pixels_like_the_base64_key(self) -> None:
        disk = Disk()

        result = await _store(disk).externalize([_block(PNG, key="data")])

        assert result == [_reference(PNG, "png", "image/png")]

    @pytest.mark.asyncio
    async def test_base64_a_server_wrapped_into_lines_is_read(self) -> None:
        disk = Disk()
        encoded = base64.b64encode(PNG).decode("ascii")
        wrapped = "\r\n".join(encoded[start : start + 16] for start in range(0, len(encoded), 16))

        result = await _store(disk).externalize([{"type": "image", "base64": wrapped}])

        assert result == [_reference(PNG, "png", "image/png")]
        assert disk.files == {_path(PNG, "png"): PNG}

    @pytest.mark.asyncio
    async def test_a_picture_returned_twice_is_one_file_listed_once(self) -> None:
        disk = Disk()
        store = _store(disk)

        first = await store.externalize([_block(PNG)])
        second = await store.externalize(_block(PNG))

        assert first == [second]
        assert list(disk.files) == [_path(PNG, "png")]
        assert store.saved == (_path(PNG, "png"),)

    @pytest.mark.asyncio
    async def test_the_store_lists_what_it_saved_in_arrival_order(self) -> None:
        disk = Disk()
        store = _store(disk)

        await store.externalize([_block(PNG)])
        await store.externalize([_block(JPEG), _block(GIF)])

        assert store.saved == (_path(PNG, "png"), _path(JPEG, "jpg"), _path(GIF, "gif"))


class TestTheShapesOfAToolResult:
    @pytest.mark.asyncio
    async def test_a_content_and_artifact_tuple_keeps_its_shape_and_its_artifact(self) -> None:
        disk = Disk()
        artifact = {"structured_content": {"width": 640}}

        result = await _store(disk).externalize(([_block(PNG)], artifact))

        assert result == ([_reference(PNG, "png", "image/png")], artifact)

    @pytest.mark.asyncio
    async def test_a_lone_block_comes_back_as_a_lone_block(self) -> None:
        disk = Disk()

        result = await _store(disk).externalize(_block(PNG))

        assert result == _reference(PNG, "png", "image/png")

    @pytest.mark.asyncio
    async def test_what_holds_no_pixels_comes_back_unchanged(self) -> None:
        disk = Disk()
        by_url = {"type": "image", "url": "https://example.com/chart.png"}
        empty = {"type": "image", "base64": ""}
        untouched: list[object] = [
            "plain text",
            {"type": "text", "text": "hello"},
            by_url,
            empty,
            {"type": "file", "base64": "AAAA"},
            7,
            None,
        ]

        assert await _store(disk).externalize(untouched) == untouched
        for value in ("a string", 3, None, (), {"type": "text", "text": "hi"}, [], by_url):
            assert await _store(disk).externalize(value) == value
        assert disk.writes == []


class TestAPictureThatIsNotKept:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "data",
        [BMP, b"<html><body>not a picture</body></html>", b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"\x89PN"],
    )
    async def test_bytes_that_are_not_a_vision_format_become_a_note(self, data: bytes) -> None:
        disk = Disk()
        store = _store(disk)

        result = await store.externalize([_block(data, "image/png")])

        assert result == [_note("it is not a PNG, JPEG, GIF or WebP picture")]
        assert disk.writes == []
        assert store.saved == ()

    @pytest.mark.asyncio
    async def test_data_that_is_not_base64_becomes_a_note(self) -> None:
        disk = Disk()

        result = await _store(disk).externalize(
            [{"type": "image", "base64": "not base64 !!!", "mime_type": "image/png"}]
        )

        assert result == [_note("its data is not valid base64")]
        assert disk.writes == []

    @pytest.mark.asyncio
    async def test_a_stray_character_inside_otherwise_valid_base64_is_refused(self) -> None:
        disk = Disk()
        encoded = base64.b64encode(PNG).decode("ascii")
        middle = len(encoded) // 2

        result = await _store(disk).externalize([{"type": "image", "base64": f"{encoded[:middle]}!{encoded[middle:]}"}])

        assert result == [_note("its data is not valid base64")]
        assert disk.writes == []

    @pytest.mark.asyncio
    async def test_a_payload_over_the_size_limit_is_refused_before_it_is_decoded(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def decoded(*_: object, **__: object) -> bytes:
            raise AssertionError("an oversized payload must not be decoded")

        monkeypatch.setattr(result_images, "_MAX_BASE64_CHARS", 100)
        monkeypatch.setattr(result_images.base64, "b64decode", decoded)
        disk = Disk()

        result = await _store(disk).externalize([{"type": "image", "base64": "A" * 101}])

        assert result == [_note("it is too large")]
        assert disk.writes == []

    @pytest.mark.asyncio
    async def test_only_the_first_pictures_of_a_result_are_kept(self) -> None:
        disk = Disk()
        store = _store(disk)
        pictures = [PNG + bytes([n]) for n in range(MAX_IMAGES_PER_RESULT + 2)]

        result = await store.externalize([_block(data) for data in pictures])

        assert isinstance(result, list)
        kept, dropped = result[:MAX_IMAGES_PER_RESULT], result[MAX_IMAGES_PER_RESULT:]
        assert kept == [_reference(data, "png", "image/png") for data in pictures[:MAX_IMAGES_PER_RESULT]]
        assert dropped == [_note(f"only the first {MAX_IMAGES_PER_RESULT} pictures of a result are kept")] * 2
        assert len(store.saved) == MAX_IMAGES_PER_RESULT

    @pytest.mark.asyncio
    async def test_the_limit_counts_pictures_not_blocks(self) -> None:
        disk = Disk()
        text = {"type": "text", "text": "caption"}
        blocks: list[dict[str, object]] = []
        expected: list[dict[str, object]] = []
        for n in range(MAX_IMAGES_PER_RESULT):
            picture = PNG + bytes([n])
            blocks += [text, _block(picture)]
            expected += [text, _reference(picture, "png", "image/png")]

        result = await _store(disk).externalize(blocks)

        assert result == expected
        assert len(disk.files) == MAX_IMAGES_PER_RESULT

    @pytest.mark.asyncio
    async def test_a_folder_that_refuses_the_write_costs_the_picture_not_the_call(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        disk = Disk(refusal=PermissionError("outside the workspace"))
        store = _store(disk)

        with caplog.at_level("WARNING"):
            result = await store.externalize([_block(PNG)])

        assert result == [_note("it could not be written to the workspace")]
        assert store.saved == ()
        assert "outside the workspace" in caplog.text

    @pytest.mark.asyncio
    @pytest.mark.parametrize("store", [ResultImageStore(), ResultImageStore(cast("CodeExecutor", Disk()), None)])
    async def test_a_store_with_nowhere_to_write_turns_every_picture_into_a_note(self, store: ResultImageStore) -> None:
        result = await store.externalize([_block(PNG)])

        assert result == [_note("there is no workspace to save it in")]
        assert store.saved == ()


class TestTheFolder:
    @pytest.mark.parametrize(
        ("session_id", "folder"),
        [
            ("chat_abc-1", ".context/abc-1/mcp_images"),
            ("abc-1", ".context/abc-1/mcp_images"),
            ("../../etc", ".context/etc/mcp_images"),
            ("a/b c", ".context/a_b_c/mcp_images"),
        ],
    )
    def test_it_is_the_chats_context_folder_and_never_leaves_the_workspace(self, session_id: str, folder: str) -> None:
        assert images_dir(session_id) == folder

    def test_it_sits_beside_the_evicted_outputs_of_the_same_chat(self) -> None:
        from myrm_agent_harness.agent.context_management.infra.evicted import evicted_rel_path

        evicted = Path(evicted_rel_path("chat_abc", "output_00000000.txt"))

        assert Path(images_dir("chat_abc")).parent == evicted.parent.parent
