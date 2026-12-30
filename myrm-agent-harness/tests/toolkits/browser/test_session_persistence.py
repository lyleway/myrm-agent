"""Unit tests for SessionPersistence"""

import os
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.browser.session.session_persistence import SessionPersistence
from myrm_agent_harness.toolkits.browser.session_vault import SessionVault
from myrm_agent_harness.toolkits.browser.session_vault.backends import FileVaultBackend
from tests.toolkits.browser._session_persistence_support import EXAMPLE_ORIGIN, MockSessionEntry, make_context


class TestSessionPersistence:
    """SessionPersistence 单元测试"""

    @pytest.mark.asyncio
    async def test_save(self):
        """测试保存会话"""
        mock_vault = MagicMock()
        mock_vault.save = AsyncMock()

        mock_context = MagicMock()
        mock_context.storage_state = AsyncMock(
            return_value={
                "cookies": [
                    {"domain": "example.com", "name": "token", "value": "abc"},
                    {"domain": "other.com", "name": "session", "value": "xyz"},
                ],
                "origins": [],
            }
        )

        persistence = SessionPersistence(mock_vault)
        result = await persistence.save(mock_context, "example.com", EXAMPLE_ORIGIN, origin_loaded=True)

        assert "Saved encrypted session" in result
        assert "1 cookies" in result

        mock_vault.save.assert_called_once()
        call_args = mock_vault.save.call_args[1]
        assert call_args["domain"] == "example.com"
        assert call_args["origin"] == EXAMPLE_ORIGIN
        assert len(call_args["storage_state"]["cookies"]) == 1
        assert call_args["storage_state"]["cookies"][0]["domain"] == "example.com"

    @pytest.mark.asyncio
    async def test_save_refuses_when_nothing_matches_the_domain(self):
        """A host-only cookie of www.example.com is not saved under the bare key; the tool must say so, not report success."""
        mock_vault = MagicMock()
        mock_vault.save = AsyncMock()

        mock_context = MagicMock()
        mock_context.storage_state = AsyncMock(
            return_value={
                "cookies": [{"domain": "www.example.com", "name": "sid", "value": "abc"}],
                "origins": [],
            }
        )

        result = await SessionPersistence(mock_vault).save(
            mock_context, "example.com", EXAMPLE_ORIGIN, origin_loaded=True
        )

        assert result.startswith("Error:")
        assert "'example.com'" in result
        assert "exact hostname" in result
        mock_vault.save.assert_not_called()

    @pytest.mark.asyncio
    async def test_save_refuses_local_storage_of_another_origin(self):
        """An unrelated origin's localStorage is not this domain's login, so an empty save must not overwrite the vault."""
        mock_vault = MagicMock()
        mock_vault.save = AsyncMock()

        mock_context = MagicMock()
        mock_context.storage_state = AsyncMock(
            return_value={
                "cookies": [],
                "origins": [{"origin": "https://other.example", "localStorage": [{"name": "k", "value": "v"}]}],
            }
        )

        result = await SessionPersistence(mock_vault).save(
            mock_context, "example.com", EXAMPLE_ORIGIN, origin_loaded=True
        )

        assert result.startswith("Error:")
        mock_vault.save.assert_not_called()

    @pytest.mark.asyncio
    async def test_save_by_full_hostname_keeps_host_only_and_parent_domain_cookies(self):
        """The hostname the user sees in the address bar matches the cookies of that host and of its parent domain."""
        mock_vault = MagicMock()
        mock_vault.save = AsyncMock()

        mock_context = MagicMock()
        mock_context.storage_state = AsyncMock(
            return_value={
                "cookies": [
                    {"domain": "www.example.com", "name": "sid", "value": "a"},
                    {"domain": ".example.com", "name": "pref", "value": "b"},
                    {"domain": "other.com", "name": "x", "value": "c"},
                ],
                "origins": [],
            }
        )

        result = await SessionPersistence(mock_vault).save(
            mock_context, "www.example.com", "https://www.example.com", origin_loaded=True
        )

        assert "Saved encrypted session" in result
        assert "2 cookies" in result
        saved = mock_vault.save.call_args[1]["storage_state"]["cookies"]
        assert {cookie["name"] for cookie in saved} == {"sid", "pref"}

    @pytest.mark.asyncio
    async def test_save_keeps_a_session_that_holds_only_local_storage(self):
        """A login kept purely in localStorage is a session worth saving."""
        mock_vault = MagicMock()
        mock_vault.save = AsyncMock()

        mock_context = MagicMock()
        mock_context.storage_state = AsyncMock(
            return_value={
                "cookies": [],
                "origins": [{"origin": EXAMPLE_ORIGIN, "localStorage": [{"name": "token", "value": "t"}]}],
            }
        )

        result = await SessionPersistence(mock_vault).save(
            mock_context, "example.com", EXAMPLE_ORIGIN, origin_loaded=True
        )

        assert "Saved encrypted session" in result
        assert "0 cookies, 1 localStorage items" in result
        mock_vault.save.assert_called_once()

    @pytest.mark.asyncio
    async def test_restore(self):
        """测试恢复会话"""
        mock_vault = MagicMock()
        mock_entry = MockSessionEntry(
            storage_state={
                "cookies": [{"domain": "example.com", "name": "token", "value": "abc"}],
                "origins": [
                    {
                        "origin": EXAMPLE_ORIGIN,
                        "localStorage": [{"name": "key", "value": "val"}],
                    }
                ],
            },
            origin=EXAMPLE_ORIGIN,
        )
        mock_vault.load = AsyncMock(return_value=mock_entry)

        mock_context = make_context({})

        persistence = SessionPersistence(mock_vault)
        result = await persistence.restore(mock_context, "example.com")

        assert "Restored encrypted session" in result
        mock_context.add_cookies.assert_called_once()
        mock_context.add_init_script.assert_called_once()

    @pytest.mark.asyncio
    async def test_restore_not_found(self):
        """测试恢复不存在的会话"""
        mock_vault = MagicMock()
        mock_vault.load = AsyncMock(return_value=None)

        mock_context = MagicMock()

        persistence = SessionPersistence(mock_vault)
        result = await persistence.restore(mock_context, "example.com")

        assert "No saved session found" in result

    @pytest.mark.asyncio
    async def test_list_domains_empty(self):
        """测试列出空会话列表"""
        mock_vault = MagicMock()
        mock_vault.list_domains = AsyncMock(return_value=[])

        persistence = SessionPersistence(mock_vault)
        result = await persistence.list_domains()

        assert result == "No saved sessions"

    @pytest.mark.asyncio
    async def test_list_domains_with_data(self):
        """测试列出会话列表"""
        mock_vault = MagicMock()
        mock_vault.list_domains = AsyncMock(return_value=["github.com", "gitlab.com"])

        persistence = SessionPersistence(mock_vault)
        result = await persistence.list_domains()

        assert "Saved sessions:" in result
        assert "github.com" in result
        assert "gitlab.com" in result

    @pytest.mark.asyncio
    async def test_delete_success(self):
        """测试删除成功"""
        mock_vault = MagicMock()
        mock_vault.delete = AsyncMock(return_value=True)

        persistence = SessionPersistence(mock_vault)
        result = await persistence.delete("example.com")

        assert "Deleted encrypted session" in result

    @pytest.mark.asyncio
    async def test_delete_not_found(self):
        """测试删除不存在的会话"""
        mock_vault = MagicMock()
        mock_vault.delete = AsyncMock(return_value=False)

        persistence = SessionPersistence(mock_vault)
        result = await persistence.delete("example.com")

        assert "No saved session found" in result

    @pytest.mark.asyncio
    async def test_cleanup_expired(self):
        """测试清理过期会话"""
        mock_vault = MagicMock()
        mock_vault.cleanup_expired = AsyncMock(return_value=3)

        persistence = SessionPersistence(mock_vault)
        removed = await persistence.cleanup_expired()

        assert removed == 3
        mock_vault.cleanup_expired.assert_called_once()

    @pytest.mark.asyncio
    async def test_cleanup_expired_exception(self):
        """测试清理过期会话异常"""
        mock_vault = MagicMock()
        mock_vault.cleanup_expired = AsyncMock(side_effect=Exception("Cleanup failed"))

        persistence = SessionPersistence(mock_vault)
        removed = await persistence.cleanup_expired()

        assert removed == 0

    @pytest.mark.asyncio
    async def test_load_entry_follows_what_load_returns(self):
        """load_entry reads through load, so a domain load refuses (absent or unreadable) does not count as held"""
        mock_vault = MagicMock()
        mock_vault.load = AsyncMock(side_effect=[MockSessionEntry(storage_state={}), None])

        persistence = SessionPersistence(mock_vault)

        assert await persistence.load_entry("example.com") is not None
        assert await persistence.load_entry("other.test") is None

    @pytest.mark.asyncio
    async def test_load_entry_reports_an_unreadable_session_as_absent(self):
        mock_vault = MagicMock()
        mock_vault.load = AsyncMock(side_effect=OSError("disk unreadable"))

        persistence = SessionPersistence(mock_vault)

        assert await persistence.load_entry("example.com") is None

    @pytest.mark.asyncio
    async def test_load_entry_treats_an_expired_session_as_absent_on_a_real_vault(self, tmp_path: Path) -> None:
        """An expired file is removed as load reads it, so a session that expired is not reported as held."""
        vault = SessionVault(FileVaultBackend(tmp_path), os.urandom(32))
        await vault.save("expired.test", {"cookies": []}, ttl_days=-1)
        await vault.save("fresh.test", {"cookies": []})

        persistence = SessionPersistence(vault)

        assert await persistence.load_entry("expired.test") is None
        assert await persistence.load_entry("fresh.test") is not None
        assert await vault.list_domains() == ["fresh.test"]

    @pytest.mark.asyncio
    async def test_restore_exception_handling(self):
        """测试 restore 的内部异常处理"""
        mock_vault = MagicMock()
        mock_entry = MockSessionEntry(
            storage_state={
                "cookies": [{"domain": "example.com", "name": "token", "value": "abc"}],
                "origins": [
                    {
                        "origin": EXAMPLE_ORIGIN,
                        "localStorage": [{"name": "key", "value": "val"}],
                    }
                ],
            },
            origin=EXAMPLE_ORIGIN,
        )
        mock_vault.load = AsyncMock(return_value=mock_entry)

        mock_context = MagicMock()
        mock_context.add_cookies = AsyncMock(side_effect=Exception("Cookie error"))

        persistence = SessionPersistence(mock_vault)
        result = await persistence.restore(mock_context, "example.com")

        assert "Error: Failed to inject cookies" in result

        # Test localStorage injection exception (via add_init_script)
        mock_context.add_cookies = AsyncMock()
        mock_context.add_init_script = AsyncMock(side_effect=Exception("Script error"))

        result2 = await persistence.restore(mock_context, "example.com")
        assert "Restored encrypted session" in result2

    def test_is_cookie_for_domain_exact_match(self):
        """测试 Cookie 域名精确匹配"""
        assert SessionPersistence.is_cookie_for_domain("example.com", "example.com") is True
        assert SessionPersistence.is_cookie_for_domain("example.com", "sub.example.com") is False

    def test_is_cookie_for_domain_leading_dot(self):
        """测试 Cookie 域名 leading dot 匹配"""
        assert SessionPersistence.is_cookie_for_domain(".example.com", "example.com") is True
        assert SessionPersistence.is_cookie_for_domain(".example.com", "api.example.com") is True
        assert SessionPersistence.is_cookie_for_domain(".example.com", "other.com") is False
        assert SessionPersistence.is_cookie_for_domain(".example.com", "notexample.com") is False

    def test_is_cookie_for_domain_case_insensitive(self):
        """测试 Cookie 域名大小写不敏感"""
        assert SessionPersistence.is_cookie_for_domain("Example.COM", "example.com") is True
        assert SessionPersistence.is_cookie_for_domain(".EXAMPLE.COM", "API.example.com") is True

    def test_is_cookie_for_domain_strips_target_port(self):
        """Cookie domains never carry a port — a ``host:port`` target must still match."""
        assert SessionPersistence.is_cookie_for_domain("127.0.0.1", "127.0.0.1:8080") is True
        assert SessionPersistence.is_cookie_for_domain("127.0.0.1", "127.0.0.1") is True
        assert SessionPersistence.is_cookie_for_domain(".example.com", "example.com:8443") is True
        assert SessionPersistence.is_cookie_for_domain(".example.com", "api.example.com:8443") is True
        assert SessionPersistence.is_cookie_for_domain("127.0.0.1", "127.0.0.2:8080") is False
