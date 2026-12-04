"""Integration & unit tests for x-live-search PTC skill architecture.

Verifies:
1. x-live-search skill uses PTC paradigm (0 vendor Action Tools registered at Turn1).
2. Standard sandbox execution script (search.py) validation, error handling, parameter parsing.
"""

from __future__ import annotations

import importlib.util
import io
import json
import urllib.error
import urllib.request
from collections.abc import Mapping
from contextlib import redirect_stderr
from email.message import Message
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import pytest

from app.core.skills.gates.oauth_availability import X_LIVE_SEARCH_SKILL_ID

if TYPE_CHECKING:
    from app.ai_agents.general_agent.tool_setup import ToolSetupMixin

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "assets" / "prebuilt_skills" / "x-live-search" / "scripts" / "search.py"


def _load_search_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("x_search_script", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


x_search_script = _load_search_script()


def _make_search_mixin(*, skill_ids: list[str] | None) -> ToolSetupMixin:
    from app.ai_agents.general_agent.tool_setup import ToolSetupMixin

    mixin = ToolSetupMixin.__new__(ToolSetupMixin)
    mixin.enable_web_search = True
    mixin.search_service_cfg = MagicMock()
    mixin.reranker_config = None
    mixin.enable_advanced_retrieval = False
    mixin.embedding_config = None
    mixin.fetch_raw_webpage = False
    mixin.image_generation_params = None
    mixin.video_generation_params = None
    mixin.tts_params = None
    mixin.model_cfg = MagicMock(model="test-model", api_key="k", base_url="http://localhost")
    mixin.skill_ids = skill_ids or []
    return mixin


def test_x_live_search_registers_zero_action_tools() -> None:
    """x-live-search must not register any vendor Action Tools into Turn1 tools (PTC decoupled)."""
    mixin = _make_search_mixin(skill_ids=[X_LIVE_SEARCH_SKILL_ID])
    tools: list[object] = []

    with patch("app.config.deploy_mode.is_local_mode", return_value=True):
        mixin._setup_search_and_basic_tools(tools)

    assert not any(getattr(t, "name", None) == "x_search_tool" for t in tools)


class TestXLiveSearchSandboxScript:
    def test_normalize_handles(self) -> None:
        assert x_search_script._normalize_handles(["@elonmusk", "sama", "  @openai "]) == [
            "elonmusk",
            "sama",
            "openai",
        ]

    def test_normalize_handles_exceed_max(self) -> None:
        with pytest.raises(ValueError, match="Maximum 20 handles"):
            x_search_script._normalize_handles([f"user{i}" for i in range(22)])

    def test_normalize_handles_at_max_boundary(self) -> None:
        handles = x_search_script._normalize_handles([f"user{i}" for i in range(20)])
        assert len(handles) == 20

    def test_validate_date_range(self) -> None:
        assert x_search_script._validate_date_range("2026-08-01", "2026-08-31") is None
        assert "must be YYYY-MM-DD" in (x_search_script._validate_date_range("2026/08/01", "") or "")
        assert "must be on or before" in (x_search_script._validate_date_range("2026-08-31", "2026-08-01") or "")
        assert "is in the future" in (x_search_script._validate_date_range("2099-01-01", "2099-01-02") or "")

    def test_missing_credentials_fails_cleanly(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Guard against a dev/CI machine exporting XAI_API_KEY, which would
        # silently bypass the missing-credentials branch.
        monkeypatch.delenv("XAI_API_KEY", raising=False)
        monkeypatch.delenv("XAI_BASE_URL", raising=False)
        buf = io.StringIO()
        with redirect_stderr(buf):
            ret = x_search_script.execute_search("test query", api_key="")
        assert ret == 1
        assert "xAI credentials not configured" in buf.getvalue()

    def test_mutually_exclusive_handles_fail(self) -> None:
        buf = io.StringIO()
        with redirect_stderr(buf):
            ret = x_search_script.execute_search(
                "test query",
                allowed_handles=["a"],
                excluded_handles=["b"],
                api_key="test-key",
            )
        assert ret == 1
        assert "cannot be used together" in buf.getvalue()

    def test_extract_response_text_both_formats(self) -> None:
        # 1. direct output_text
        payload1 = {"output_text": "Direct answer here"}
        assert x_search_script._extract_response_text(payload1) == "Direct answer here"

        # 2. structured output list
        payload2 = {
            "output": [
                {
                    "type": "message",
                    "content": [
                        {"type": "output_text", "text": "Structured part 1"},
                        {"type": "text", "text": "Structured part 2"},
                    ],
                }
            ]
        }
        assert x_search_script._extract_response_text(payload2) == "Structured part 1\n\nStructured part 2"

    def test_extract_inline_citations(self) -> None:
        payload = {
            "output": [
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "Check this out",
                            "annotations": [
                                {"type": "url_citation", "url": "https://x.com/user/status/123", "title": "Post Title"}
                            ],
                        }
                    ],
                }
            ]
        }
        citations = x_search_script._extract_inline_citations(payload)
        assert len(citations) == 1
        assert citations[0]["url"] == "https://x.com/user/status/123"
        assert citations[0]["title"] == "Post Title"

    def test_validate_base_url_security(self) -> None:
        # Allowed host
        assert x_search_script._validate_base_url("https://api.x.ai/v1") == "https://api.x.ai/v1"
        # Disallowed scheme / host fallback to default
        assert x_search_script._validate_base_url("http://malicious.site/v1") == x_search_script._DEFAULT_XAI_BASE_URL
        assert x_search_script._validate_base_url("https://attacker.com/v1") == x_search_script._DEFAULT_XAI_BASE_URL

    def test_source_label(self) -> None:
        # xAI `url_citation` titles are inline citation numbers ("1", "2"), not page titles.
        assert x_search_script._source_label("1", "https://x.com/elonmusk/status/123") == "@elonmusk post"
        assert x_search_script._source_label("", "https://x.com/karpathy") == "@karpathy"
        assert x_search_script._source_label("4", "https://www.x.com/sama/status/9") == "@sama post"
        # Real page titles are preserved.
        assert x_search_script._source_label("My Blog Post", "https://example.com/post") == "My Blog Post"
        # Numeric title on a non-x.com URL falls back to the URL itself.
        assert x_search_script._source_label("2", "https://example.com/post") == "https://example.com/post"
        # Reserved x.com path prefixes carry no handle; fall back to the URL.
        assert x_search_script._source_label("3", "https://x.com/i/lists/1") == "https://x.com/i/lists/1"
        assert x_search_script._source_label("5", "https://x.com/search?q=ai") == "https://x.com/search?q=ai"

    @staticmethod
    def _fake_urlopen_response(payload: Mapping[str, object]) -> MagicMock:
        fake = MagicMock()
        fake.__enter__.return_value = fake
        fake.__exit__.return_value = False
        fake.read.return_value = json.dumps(payload).encode("utf-8")
        return fake

    def test_execute_search_merges_citations_with_readable_labels(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setenv("XAI_API_KEY", "test-key")
        # Both inline annotations and top-level citations, with numeric titles.
        payload = {
            "output": [
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "AI news summary",
                            "annotations": [{"type": "url_citation", "url": "https://x.com/elonmusk/status/1", "title": "1"}],
                        }
                    ],
                }
            ],
            "citations": [{"url": "https://x.com/karpathy/status/2", "title": "2"}],
        }
        with patch("urllib.request.urlopen", return_value=self._fake_urlopen_response(payload)):
            ret = x_search_script.execute_search("AI news")
        captured = capsys.readouterr()
        assert ret == 0
        assert "AI news summary" in captured.out
        assert "- [@elonmusk post](https://x.com/elonmusk/status/1)" in captured.out
        assert "- [@karpathy post](https://x.com/karpathy/status/2)" in captured.out
        # No honest note when citations exist.
        assert "Note:" not in captured.out

    def test_execute_search_no_citations_without_filters_warns_honestly(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setenv("XAI_API_KEY", "test-key")
        payload = {"output": [{"type": "message", "content": [{"type": "output_text", "text": "Generic answer."}]}]}
        with patch("urllib.request.urlopen", return_value=self._fake_urlopen_response(payload)):
            ret = x_search_script.execute_search("AI news")
        captured = capsys.readouterr()
        assert ret == 0
        assert "No X post citations were returned by this search" in captured.out

    def test_execute_search_no_citations_with_filters_warns_honestly(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setenv("XAI_API_KEY", "test-key")
        payload = {"output": [{"type": "message", "content": [{"type": "output_text", "text": "Generic answer."}]}]}
        with patch("urllib.request.urlopen", return_value=self._fake_urlopen_response(payload)):
            ret = x_search_script.execute_search("AI news", allowed_handles=["elonmusk"])
        captured = capsys.readouterr()
        assert ret == 0
        assert "No matching posts found for the specified filters" in captured.out

    def test_execute_search_builds_full_x_search_tool_payload(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Lock the wire-level contract: tool filters, model, store, and timeout."""
        monkeypatch.setenv("XAI_API_KEY", "test-key")
        captured: dict[str, object] = {}

        def _capture_urlopen(req: urllib.request.Request, timeout: int | None = None) -> MagicMock:
            assert isinstance(req.data, bytes)
            captured["body"] = json.loads(req.data.decode("utf-8"))
            captured["timeout"] = timeout
            return self._fake_urlopen_response({"output_text": "ok"})

        with patch("urllib.request.urlopen", side_effect=_capture_urlopen):
            ret = x_search_script.execute_search(
                "AI news",
                allowed_handles=["@elonmusk"],
                from_date="2026-08-01",
                to_date="2026-08-31",
                enable_image_understanding=True,
                enable_video_understanding=True,
            )

        assert ret == 0
        body = captured["body"]
        assert isinstance(body, dict)
        assert body["model"] == "grok-4.6"
        assert body["store"] is False
        tool = body["tools"][0]
        assert tool["type"] == "x_search"
        assert tool["allowed_x_handles"] == ["elonmusk"]  # '@' stripped by _normalize_handles
        assert tool["from_date"] == "2026-08-01"
        assert tool["to_date"] == "2026-08-31"
        assert tool["enable_image_understanding"] is True
        assert tool["enable_video_understanding"] is True
        assert captured["timeout"] == 180

    def test_execute_search_retries_on_5xx_then_succeeds(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setenv("XAI_API_KEY", "test-key")
        calls = {"count": 0}

        def _flaky_urlopen(req: urllib.request.Request, timeout: int | None = None) -> MagicMock:
            calls["count"] += 1
            if calls["count"] == 1:
                raise urllib.error.HTTPError(
                    req.full_url,
                    500,
                    "Server Error",
                    Message(),
                    io.BytesIO(b"temporary"),
                )
            return self._fake_urlopen_response({"output_text": "recovered"})

        with patch("urllib.request.urlopen", side_effect=_flaky_urlopen), patch("time.sleep"):
            ret = x_search_script.execute_search("AI news")

        assert ret == 0
        assert calls["count"] == 2
        assert "recovered" in capsys.readouterr().out

    def test_execute_search_fails_fast_on_4xx_without_retry(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setenv("XAI_API_KEY", "test-key")
        calls = {"count": 0}

        def _unauthorized(req: urllib.request.Request, timeout: int | None = None) -> MagicMock:
            calls["count"] += 1
            raise urllib.error.HTTPError(
                req.full_url,
                401,
                "Unauthorized",
                Message(),
                io.BytesIO(b'{"error":"bad key"}'),
            )

        with patch("urllib.request.urlopen", side_effect=_unauthorized), patch("time.sleep") as mock_sleep:
            buf = io.StringIO()
            with redirect_stderr(buf):
                ret = x_search_script.execute_search("AI news")

        assert ret == 1
        assert calls["count"] == 1
        mock_sleep.assert_not_called()
        assert "HTTP 401" in buf.getvalue()
        capsys.readouterr()
