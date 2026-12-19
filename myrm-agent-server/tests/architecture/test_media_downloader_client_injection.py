"""Architecture test: only the audited providers hand their own HTTP client to the media downloader."""

from __future__ import annotations

import ast
from pathlib import Path

_APP_ROOT = Path(__file__).resolve().parent.parent.parent / "app"

# The downloader fetches URLs that come from message content, with whichever client it is given. These providers keep a
# plain ``httpx.AsyncClient()`` that carries no default header, and the downloader refuses a client that does. A provider
# whose client carries a token (Slack, Mattermost, Zalo) lets the downloader make its own client instead.
_ALLOWED_FILES = frozenset(
    {
        "channels/providers/dingtalk/api.py",
        "channels/providers/imessage/outbound.py",
        "channels/providers/signal/channel.py",
        "channels/providers/wechat/official_channel.py",
        "channels/providers/wecom/channel.py",
    }
)


def _builds_downloader(call: ast.Call) -> bool:
    func = call.func
    return (isinstance(func, ast.Name) and func.id == "MediaDownloader") or (
        isinstance(func, ast.Attribute) and func.attr == "MediaDownloader"
    )


def _files_injecting_a_client(root: Path) -> set[str]:
    """Return the files under ``root`` that build a ``MediaDownloader`` with ``http_client=`` (or a ``**`` expansion)."""
    found: set[str] = set()
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(
            isinstance(node, ast.Call)
            and _builds_downloader(node)
            and any(keyword.arg in (None, "http_client") for keyword in node.keywords)
            for node in ast.walk(tree)
        ):
            found.add(path.relative_to(root).as_posix())
    return found


def test_only_the_listed_files_hand_a_client_to_the_downloader() -> None:
    assert sorted(_files_injecting_a_client(_APP_ROOT) - _ALLOWED_FILES) == [], (
        "Let MediaDownloader make its own client (async with MediaDownloader() as downloader) unless the provider's "
        "client is a plain httpx.AsyncClient() with no default header."
    )


def test_every_listed_file_still_hands_a_client_to_the_downloader() -> None:
    assert sorted(_ALLOWED_FILES - _files_injecting_a_client(_APP_ROOT)) == [], (
        "a listed file that no longer hands one over must leave the list"
    )


def test_detector_flags_a_handed_over_client_and_not_a_downloader_that_makes_its_own(tmp_path: Path) -> None:
    (tmp_path / "injects.py").write_text("downloader = MediaDownloader(http_client=self._http)\n", encoding="utf-8")
    (tmp_path / "expands.py").write_text("downloader = media.MediaDownloader(**options)\n", encoding="utf-8")
    (tmp_path / "own.py").write_text(
        "async def run():\n    async with MediaDownloader(enable_default_cache=True) as downloader:\n        pass\n",
        encoding="utf-8",
    )
    (tmp_path / "other.py").write_text("client = Other(http_client=self._http)\n", encoding="utf-8")
    assert _files_injecting_a_client(tmp_path) == {"injects.py", "expands.py"}
