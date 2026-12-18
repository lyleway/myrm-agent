"""AppSettings 配置中心测试

覆盖场景:
- C1: 默认值加载
- C2: 环境变量 override
- C3: validate_for_sandbox() 校验
- C4: SecretStr 字段
- C5: field_validator (port / pool_size / busy_timeout)
- C6: config_summary() 脱敏
- C9: 嵌套子配置独立性
"""

import os
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config.settings import (
    AppSettings,
    DatabaseSettings,
    McpSettings,
    WebUISettings,
)


def _make_settings(**overrides: str) -> AppSettings:
    """创建隔离的 AppSettings 实例。

    对于根级字段（port, sandbox_api_key 等），通过环境变量覆盖。
    注意: 嵌套子配置在类定义时已构造默认实例，运行时环境变量无法影响。
    需要测试子配置环境变量时，应直接构造对应的子配置类。
    """
    old_env: dict[str, str | None] = {}
    for k, v in overrides.items():
        old_env[k] = os.environ.get(k)
        os.environ[k] = v
    try:
        return AppSettings()
    finally:
        for k, old_v in old_env.items():
            if old_v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old_v


# ---------------------------------------------------------------------------
# C1: 默认值加载
# ---------------------------------------------------------------------------


class TestDefaultValues:
    def test_root_defaults(self) -> None:
        s = _make_settings()
        assert s.port == 8080
        assert s.host == "127.0.0.1"
        assert s.app_name == "MyrmAgent"
        assert s.api_prefix == "/api/v1"

    def test_listen_host_default_is_loopback_in_every_bare_install_source(self) -> None:
        """A bare `python run.py` or a copied `.env.example` listens on loopback only.

        The default lives in three places that are read independently (settings field, run.py,
        env template); a container that needs every interface sets `HOST` or `--host` itself.
        """
        server_root = Path(__file__).resolve().parents[2]
        run_default = re.search(r'os\.getenv\("HOST", "([^"]+)"\)', (server_root / "run.py").read_text(encoding="utf-8"))
        template_host = re.search(r"^HOST=(\S+)", (server_root / ".env.example").read_text(encoding="utf-8"), re.MULTILINE)
        assert run_default is not None, "run.py no longer reads HOST with a literal default"
        assert template_host is not None, ".env.example no longer lists HOST"
        assert {AppSettings.model_fields["host"].default, run_default.group(1), template_host.group(1)} == {"127.0.0.1"}

    def test_mcp_defaults(self) -> None:
        s = _make_settings()
        assert s.mcp.allow_stdio is True
        assert s.mcp.require_https is True
        assert s.mcp.max_response_size == 10 * 1024 * 1024

    def test_agent_gateway_defaults(self) -> None:
        s = _make_settings()
        assert s.agent.max_concurrent == 20
        assert s.agent.max_per_user == 3
        assert s.agent.queue_timeout == 10.0

    def test_database_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # conftest injects SQLITE_BUSY_TIMEOUT_MS=15000 (dev-aligned) so concurrent
        # SQLite writes don't flake. AppSettings.database is a class-time default
        # instance, so assert the class defaults on a freshly-built DatabaseSettings
        # with the env var removed.
        monkeypatch.delenv("SQLITE_BUSY_TIMEOUT_MS", raising=False)
        s = DatabaseSettings()
        assert s.sqlite_pool_size == 5
        assert s.sqlite_busy_timeout_ms == 30000

    def test_database_path_defaults_derive_from_state_dir(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("MEMORY_BASE_PATH", raising=False)
        monkeypatch.delenv("EVENT_LOG_DIR", raising=False)
        db = DatabaseSettings()
        from pathlib import Path

        base = Path(db.state_dir)
        assert db.sqlite_path == str(base / "data.db")
        assert db.qdrant_path == str(base / "qdrant")
        assert db.sqlite_db_path == str(base / "checkpoints.db")
        assert db.harness_dir == str(base / "harness")
        assert db.event_log_dir == str(base / "event_logs")
        assert db.memory_base_path == str(base / "memory")


# ---------------------------------------------------------------------------
# C2: 环境变量 override
# ---------------------------------------------------------------------------


class TestEnvOverride:
    def test_root_port_override(self) -> None:
        s = _make_settings(PORT="9090")
        assert s.port == 9090

    def test_mcp_prefix_override(self) -> None:
        old = os.environ.get("MCP_ALLOW_STDIO")
        os.environ["MCP_ALLOW_STDIO"] = "false"
        try:
            mcp = McpSettings()
            assert mcp.allow_stdio is False
        finally:
            if old is None:
                os.environ.pop("MCP_ALLOW_STDIO", None)
            else:
                os.environ["MCP_ALLOW_STDIO"] = old

    def test_mcp_registry_url_defaults_to_the_github_registry(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("MCP_REGISTRY_URL", raising=False)
        assert McpSettings().registry_url == "https://api.mcp.github.com"

    @pytest.mark.parametrize(
        ("configured", "expected"),
        [
            ("https://registry.modelcontextprotocol.io", "https://registry.modelcontextprotocol.io"),
            ("  https://registry.modelcontextprotocol.io/  ", "https://registry.modelcontextprotocol.io"),
            ("http://127.0.0.1:8080/registry//", "http://127.0.0.1:8080/registry"),
        ],
    )
    def test_mcp_registry_url_is_a_base_without_trailing_slash(
        self, monkeypatch: pytest.MonkeyPatch, configured: str, expected: str
    ) -> None:
        monkeypatch.setenv("MCP_REGISTRY_URL", configured)
        assert McpSettings().registry_url == expected

    @pytest.mark.parametrize("configured", ["", "registry.example.test", "ftp://registry.example.test", "file:///etc/passwd"])
    def test_mcp_registry_url_must_be_http_or_https(self, monkeypatch: pytest.MonkeyPatch, configured: str) -> None:
        monkeypatch.setenv("MCP_REGISTRY_URL", configured)
        with pytest.raises(ValidationError, match="MCP_REGISTRY_URL"):
            McpSettings()

    def test_agent_prefix_override(self) -> None:
        from app.config.settings import AgentGatewaySettings

        old = os.environ.get("AGENT_MAX_CONCURRENT")
        os.environ["AGENT_MAX_CONCURRENT"] = "50"
        try:
            ag = AgentGatewaySettings()
            assert ag.max_concurrent == 50
        finally:
            if old is None:
                os.environ.pop("AGENT_MAX_CONCURRENT", None)
            else:
                os.environ["AGENT_MAX_CONCURRENT"] = old

    def test_webui_prefix_override(self) -> None:
        old = os.environ.get("WEBUI_PORT")
        os.environ["WEBUI_PORT"] = "30000"
        try:
            webui = WebUISettings()
            assert webui.port == 30000
        finally:
            if old is None:
                os.environ.pop("WEBUI_PORT", None)
            else:
                os.environ["WEBUI_PORT"] = old

    def test_browser_pool_prefix_override(self) -> None:
        from app.config.settings import BrowserPoolSettings

        old = os.environ.get("GLOBAL_BROWSER_POOL_MAX_BROWSERS")
        os.environ["GLOBAL_BROWSER_POOL_MAX_BROWSERS"] = "10"
        try:
            bp = BrowserPoolSettings()
            assert bp.max_browsers == 10
        finally:
            if old is None:
                os.environ.pop("GLOBAL_BROWSER_POOL_MAX_BROWSERS", None)
            else:
                os.environ["GLOBAL_BROWSER_POOL_MAX_BROWSERS"] = old


# ---------------------------------------------------------------------------
# C2b: DatabaseSettings path override via env / direct arg
# ---------------------------------------------------------------------------


class TestDatabasePathOverrides:
    def test_event_log_dir_env_override(self) -> None:
        old = os.environ.get("EVENT_LOG_DIR")
        os.environ["EVENT_LOG_DIR"] = "/tmp/custom_events"
        try:
            db = DatabaseSettings()
            assert db.event_log_dir == "/private/tmp/custom_events" or db.event_log_dir == "/tmp/custom_events"
        finally:
            if old is None:
                os.environ.pop("EVENT_LOG_DIR", None)
            else:
                os.environ["EVENT_LOG_DIR"] = old

    def test_memory_base_path_env_override(self) -> None:
        old = os.environ.get("MEMORY_BASE_PATH")
        os.environ["MEMORY_BASE_PATH"] = "/tmp/custom_memory"
        try:
            db = DatabaseSettings()
            assert db.memory_base_path == "/private/tmp/custom_memory" or db.memory_base_path == "/tmp/custom_memory"
        finally:
            if old is None:
                os.environ.pop("MEMORY_BASE_PATH", None)
            else:
                os.environ["MEMORY_BASE_PATH"] = old

    def test_custom_state_dir_propagates(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from pathlib import Path

        monkeypatch.delenv("MEMORY_BASE_PATH", raising=False)
        monkeypatch.delenv("EVENT_LOG_DIR", raising=False)
        old = os.environ.get("MYRM_DATA_DIR")
        os.environ["MYRM_DATA_DIR"] = "/tmp/test-workspace"
        try:
            db = DatabaseSettings()
            base = Path(db.state_dir)
            assert db.event_log_dir == str(base / "event_logs")
            assert db.memory_base_path == str(base / "memory")
            assert db.sqlite_path == str(base / "data.db")
        finally:
            if old is None:
                os.environ.pop("MYRM_DATA_DIR", None)
            else:
                os.environ["MYRM_DATA_DIR"] = old

    def test_explicit_path_overrides_default(self) -> None:
        old_log = os.environ.get("EVENT_LOG_DIR")
        old_mem = os.environ.get("MEMORY_BASE_PATH")
        os.environ["EVENT_LOG_DIR"] = "/explicit/logs"
        os.environ["MEMORY_BASE_PATH"] = "/explicit/mem"
        try:
            db = DatabaseSettings()
            assert "/explicit/logs" in db.event_log_dir
            assert "/explicit/mem" in db.memory_base_path
        finally:
            if old_log is None:
                os.environ.pop("EVENT_LOG_DIR", None)
            else:
                os.environ["EVENT_LOG_DIR"] = old_log
            if old_mem is None:
                os.environ.pop("MEMORY_BASE_PATH", None)
            else:
                os.environ["MEMORY_BASE_PATH"] = old_mem


# ---------------------------------------------------------------------------
# C3: validate_for_sandbox()
# ---------------------------------------------------------------------------


class TestSandboxValidation:
    def test_missing_sandbox_api_key(self) -> None:
        s = _make_settings()
        with pytest.raises(RuntimeError, match="SANDBOX_API_KEY"):
            s.validate_for_sandbox()

    def test_missing_encryption_key(self) -> None:
        s = _make_settings(SANDBOX_API_KEY="test-secret")
        with pytest.raises(RuntimeError, match="CONFIG_ENCRYPTION_KEY"):
            s.validate_for_sandbox()

    def test_all_present_passes(self) -> None:
        s = _make_settings(
            SANDBOX_API_KEY="test-key",
            CONFIG_ENCRYPTION_KEY="test-enc",
        )
        s.validate_for_sandbox()


class TestCheckpointerModeValidation:
    def test_invalid_checkpointer_mode_rejected(self) -> None:
        from pydantic import ValidationError

        with pytest.raises(ValidationError, match="CHECKPOINTER_MODE"):
            DatabaseSettings(checkpointer_mode="postgres")

    def test_allowed_checkpointer_modes(self) -> None:
        assert DatabaseSettings(checkpointer_mode="").checkpointer_mode == ""
        assert DatabaseSettings(checkpointer_mode="sqlite").checkpointer_mode == "sqlite"
        assert DatabaseSettings(checkpointer_mode="memory").checkpointer_mode == "memory"
        assert DatabaseSettings(checkpointer_mode="SQLITE").checkpointer_mode == "sqlite"


# ---------------------------------------------------------------------------
# C4: SecretStr 字段
# ---------------------------------------------------------------------------


class TestSecretStr:
    def test_sandbox_api_key_redacted_in_repr(self) -> None:
        s = _make_settings(SANDBOX_API_KEY="my-super-secret")
        assert "my-super-secret" not in repr(s)
        assert s.sandbox_api_key.get_secret_value() == "my-super-secret"

    def test_config_encryption_key_get_value(self) -> None:
        s = _make_settings(CONFIG_ENCRYPTION_KEY="enc-key-123")
        assert s.config_encryption_key.get_secret_value() == "enc-key-123"

    def test_empty_secret_default(self) -> None:
        s = _make_settings()
        assert s.sandbox_api_key.get_secret_value() == ""
        assert s.internal_service_key.get_secret_value() == ""


# ---------------------------------------------------------------------------
# C5: field_validator
# ---------------------------------------------------------------------------


class TestFieldValidators:
    def test_port_valid_range(self) -> None:
        s = _make_settings(PORT="443")
        assert s.port == 443

    def test_port_below_range(self) -> None:
        with pytest.raises(ValueError, match="port must be 1-65535"):
            _make_settings(PORT="0")

    def test_port_above_range(self) -> None:
        with pytest.raises(ValueError, match="port must be 1-65535"):
            _make_settings(PORT="70000")

    def test_sqlite_pool_size_clamped_low(self) -> None:
        s = DatabaseSettings(sqlite_pool_size=-1)
        assert s.sqlite_pool_size == 1

    def test_sqlite_pool_size_clamped_high(self) -> None:
        s = DatabaseSettings(sqlite_pool_size=100)
        assert s.sqlite_pool_size == 64

    def test_sqlite_pool_overflow_clamped(self) -> None:
        s = DatabaseSettings(sqlite_pool_max_overflow=100)
        assert s.sqlite_pool_max_overflow == 64
        s = DatabaseSettings(sqlite_pool_max_overflow=-3)
        assert s.sqlite_pool_max_overflow == 0

    def test_busy_timeout_clamped(self) -> None:
        s = DatabaseSettings(sqlite_busy_timeout_ms=99999)
        assert s.sqlite_busy_timeout_ms == 60000


# ---------------------------------------------------------------------------
# C6: config_summary() 脱敏
# ---------------------------------------------------------------------------


class TestConfigSummary:
    def test_no_secret_leaked(self) -> None:
        s = _make_settings(SANDBOX_API_KEY="top-secret-value", CONFIG_ENCRYPTION_KEY="enc-key")
        summary = s.config_summary()
        assert summary["sandbox_api_key"] == "***"
        assert summary["config_encryption_key"] == "***"
        assert "top-secret-value" not in str(summary)

    def test_empty_secret_shows_not_set(self) -> None:
        s = _make_settings()
        summary = s.config_summary()
        assert summary["sandbox_api_key"] == "(not set)"
        assert summary["config_encryption_key"] == "(not set)"

    def test_contains_key_fields(self) -> None:
        s = _make_settings()
        summary = s.config_summary()
        assert "port" in summary
        assert "host" in summary
        assert "agent.max_concurrent" in summary
        assert "cp_public_ingress_url" in summary


# ---------------------------------------------------------------------------
# C9: 子配置独立性
# ---------------------------------------------------------------------------


class TestSubConfigIsolation:
    def test_mcp_independent(self) -> None:
        mcp = McpSettings()
        assert mcp.allow_stdio is True

    def test_webui_independent(self) -> None:
        webui = WebUISettings()
        assert webui.port == 25808


# ---------------------------------------------------------------------------
# C10: 宿主与工具链裸环境变量防污染隔离 (e.g. AGENT=1, SECURITY=xxx)
# ---------------------------------------------------------------------------


class TestHostEnvironmentIsolation:
    def test_raw_agent_flag_does_not_break_app_settings(self) -> None:
        """Cursor IDE or CI/CD often injects AGENT=1; AppSettings must safely ignore it."""
        s = _make_settings(AGENT="1", SECURITY="scanner_active")
        assert s.agent.max_concurrent == 20
        assert s.security.signature_enabled is False
