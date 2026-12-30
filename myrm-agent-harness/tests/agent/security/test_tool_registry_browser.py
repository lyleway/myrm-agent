"""Tests for the browser tools' permission resolution in the Tool Registry."""

import pytest

from myrm_agent_harness.agent.security.tool_registry import BUILTIN_TOOL_NAMES, resolve_permission_type


class TestBrowserToolMapping:
    """Browser tools: static and dynamic permission resolution."""

    def test_static_browser_tools(self) -> None:
        assert resolve_permission_type("browser_navigate_tool") == "browser_navigate"
        assert resolve_permission_type("browser_snapshot_tool") == "browser_read"
        assert resolve_permission_type("browser_extract_tool") == "browser_read"

    def test_browser_interact_and_manage_are_builtin(self) -> None:
        assert "browser_interact_tool" in BUILTIN_TOOL_NAMES
        assert "browser_manage_tool" in BUILTIN_TOOL_NAMES

    def test_interact_click_resolves(self) -> None:
        assert resolve_permission_type("browser_interact_tool", {"action": "click"}) == "browser_click"

    @pytest.mark.parametrize("action", ["fill", "type"])
    def test_interact_text_entry_resolves_to_fill(self, action: str) -> None:
        assert resolve_permission_type("browser_interact_tool", {"action": action}) == "browser_fill"

    def test_interact_fill_credential_resolves_to_its_own_permission(self) -> None:
        """A vault secret goes into the page under the credential permission, never the form-fill one."""
        assert resolve_permission_type("browser_interact_tool", {"action": "fill_credential"}) == "browser_credential"

    def test_interact_upload_resolves(self) -> None:
        assert resolve_permission_type("browser_interact_tool", {"action": "upload_file"}) == "browser_upload"

    def test_interact_hover_resolves_to_click(self) -> None:
        assert resolve_permission_type("browser_interact_tool", {"action": "hover"}) == "browser_click"

    def test_interact_scroll_resolves(self) -> None:
        assert resolve_permission_type("browser_interact_tool", {"action": "scroll"}) == "browser_scroll"

    def test_manage_evaluate_resolves(self) -> None:
        assert resolve_permission_type("browser_manage_tool", {"action": "evaluate"}) == "browser_evaluate"

    def test_manage_list_tabs_resolves(self) -> None:
        assert resolve_permission_type("browser_manage_tool", {"action": "list_tabs"}) == "browser_manage"

    def test_manage_close_resolves(self) -> None:
        assert resolve_permission_type("browser_manage_tool", {"action": "close"}) == "browser_manage"

    def test_manage_download_resolves(self) -> None:
        assert resolve_permission_type("browser_manage_tool", {"action": "download_url"}) == "browser_download"

    def test_interact_without_input_falls_to_builtin(self) -> None:
        assert resolve_permission_type("browser_interact_tool") == "browser_interact_tool"

    def test_manage_without_input_falls_to_builtin(self) -> None:
        assert resolve_permission_type("browser_manage_tool") == "browser_manage_tool"
