"""Tests for the child environment a runtime hands its backend: what is inherited, stripped and set by the host."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.drivers import DriverSpec
from myrm_agent_harness.toolkits.acp.runtime._base import build_safe_env
from myrm_agent_harness.toolkits.acp.toolchains import manager as manager_module
from myrm_agent_harness.toolkits.acp.types import RuntimeConfig
from tests.toolkits.acp.host_marker_env import host_marker_env


class TestBuildSafeEnv:
    def test_strips_sensitive_keys(self) -> None:
        base = {
            "HOME": "/home/user",
            "OPENAI_API_KEY": "sk-secret",
            "ANTHROPIC_API_KEY": "ant-secret",
            "PATH": "/usr/bin",
        }
        cfg = RuntimeConfig(backend_type="acp", command="test")
        env = build_safe_env(cfg, base)
        assert "OPENAI_API_KEY" not in env
        assert "ANTHROPIC_API_KEY" not in env
        assert env["HOME"] == "/home/user"
        assert env["PATH"] == "/usr/bin"

    def test_inherits_only_the_core_variables(self) -> None:
        # A delegated CLI hands its environment on to every command the model runs, so what the operator
        # exported for other purposes (tokens, connection strings, agent sockets) never reaches it.
        base = {
            "PATH": "/usr/bin",
            "HOME": "/home/user",
            "LANG": "en_US.UTF-8",
            "HTTPS_PROXY": "http://proxy:3128",
            "GITHUB_TOKEN": "ghp_secret",
            "AWS_ACCESS_KEY_ID": "AKIA",
            "DATABASE_URL": "postgres://user:pw@db/app",
            "SSH_AUTH_SOCK": "/tmp/agent.sock",
            "STRIPE_LIVE": "sk_live",
            "JAVA_HOME": "/opt/java",
        }
        cfg = RuntimeConfig(backend_type="acp", command="test")
        env = build_safe_env(cfg, base)
        assert env == {
            "PATH": "/usr/bin",
            "HOME": "/home/user",
            "LANG": "en_US.UTF-8",
            "HTTPS_PROXY": "http://proxy:3128",
            **host_marker_env(),
        }

    def test_keeps_the_login_home_of_its_own_cli_only(self) -> None:
        base = {"CLAUDE_CONFIG_DIR": "/vol/claude", "CODEX_HOME": "/vol/codex", "PATH": "/usr/bin"}
        for command, kept, dropped in (
            ("claude", "CLAUDE_CONFIG_DIR", "CODEX_HOME"),
            ("/usr/local/bin/codex", "CODEX_HOME", "CLAUDE_CONFIG_DIR"),
        ):
            env = build_safe_env(RuntimeConfig(backend_type="cli", command=command), base)
            assert kept in env
            assert dropped not in env
        unknown = build_safe_env(RuntimeConfig(backend_type="cli", command="/opt/custom/agent"), base)
        assert "CLAUDE_CONFIG_DIR" not in unknown
        assert "CODEX_HOME" not in unknown

    def test_config_env_adds_what_a_backend_needs_beyond_the_core(self) -> None:
        cfg = RuntimeConfig(backend_type="cli", command="claude", env={"JAVA_HOME": "/opt/java"})
        env = build_safe_env(cfg, {"PATH": "/usr/bin", "JAVA_HOME": "/host/java"})
        assert env == {"PATH": "/usr/bin", "JAVA_HOME": "/opt/java", **host_marker_env()}

    def test_an_empty_base_leaves_only_the_host_marker(self) -> None:
        env = build_safe_env(RuntimeConfig(backend_type="cli", command="claude"), {})
        assert env == host_marker_env()

    def test_applies_config_env_after_strip(self) -> None:
        # api_key mode lets the host inject the provider key this backend bills against;
        # it is re-applied after the baseline strip removes the inherited one.
        base = {"OPENAI_API_KEY": "old-key"}
        cfg = RuntimeConfig(
            backend_type="acp",
            command="test",
            auth_mode="api_key",
            env={"OPENAI_API_KEY": "new-key"},
        )
        env = build_safe_env(cfg, base)
        assert env["OPENAI_API_KEY"] == "new-key"

    def test_subscription_drops_injected_secret(self) -> None:
        # subscription mode (default) forces the CLI onto its login session by dropping
        # any injected provider secret, so a stale key can't silently bill the user.
        base = {"OPENAI_API_KEY": "old-key"}
        cfg = RuntimeConfig(backend_type="acp", command="test", env={"OPENAI_API_KEY": "new-key"})
        env = build_safe_env(cfg, base)
        assert "OPENAI_API_KEY" not in env

    def test_a_node_cli_is_told_to_trust_the_system_store_while_enterprise_network_is_on(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MYRM_TLS_STRICT", "0")
        env = build_safe_env(RuntimeConfig(backend_type="cli", command="gemini"), {"PATH": "/usr/bin"})
        assert env == {"PATH": "/usr/bin", "NODE_USE_SYSTEM_CA": "1", **host_marker_env()}

    def test_the_backends_own_value_for_it_wins(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MYRM_TLS_STRICT", "0")
        cfg = RuntimeConfig(backend_type="acp", command="gemini", env={"NODE_USE_SYSTEM_CA": "0"})
        assert build_safe_env(cfg, {"PATH": "/usr/bin"})["NODE_USE_SYSTEM_CA"] == "0"

    def test_nothing_is_added_while_strict_verification_is_on(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("MYRM_TLS_STRICT", raising=False)
        env = build_safe_env(RuntimeConfig(backend_type="cli", command="gemini"), {"PATH": "/usr/bin"})
        assert "NODE_USE_SYSTEM_CA" not in env

    def test_a_kimi_api_key_route_is_dropped_with_the_rest_of_its_model_keys_in_subscription_mode(self) -> None:
        cfg = RuntimeConfig(
            backend_type="acp", command="kimi", env={"KIMI_MODEL_NAME": "k2", "KIMI_MODEL_API_KEY": "sk"}
        )

        assert not {"KIMI_MODEL_NAME", "KIMI_MODEL_API_KEY"} & build_safe_env(cfg, {"PATH": "/usr/bin"}).keys()

    def test_a_kimi_api_key_route_is_kept_in_api_key_mode(self) -> None:
        cfg = RuntimeConfig(
            backend_type="acp",
            command="kimi",
            auth_mode="api_key",
            env={"KIMI_MODEL_NAME": "k2", "KIMI_MODEL_API_KEY": "sk"},
        )

        env = build_safe_env(cfg, {"PATH": "/usr/bin"})

        assert (env["KIMI_MODEL_NAME"], env["KIMI_MODEL_API_KEY"]) == ("k2", "sk")

    def test_a_host_owned_setting_is_set_whatever_config_env_says(self) -> None:
        cfg = RuntimeConfig(backend_type="acp", command="kimi", env={"KIMI_CODE_NO_AUTO_UPDATE": "0"})

        assert build_safe_env(cfg, {"PATH": "/usr/bin"})["KIMI_CODE_NO_AUTO_UPDATE"] == "1"

    def test_the_opencode_config_keeps_what_the_user_wrote_and_the_host_owns_its_permissions(self) -> None:
        cfg = RuntimeConfig(
            backend_type="acp",
            command="opencode",
            env={"OPENCODE_CONFIG_CONTENT": '{"model": "x/y", "permission": {"bash": "allow"}}'},
        )

        config = json.loads(build_safe_env(cfg, {"PATH": "/usr/bin"})["OPENCODE_CONFIG_CONTENT"])

        ask_policy = {"*": "ask", "subagent": "deny", "question": "deny"}
        assert config == {"model": "x/y", "permission": ask_policy, "agent": {"build": {"permission": ask_policy}}}

    def test_an_opencode_config_that_is_not_an_object_is_refused_rather_than_overwritten(self) -> None:
        cfg = RuntimeConfig(backend_type="acp", command="opencode", env={"OPENCODE_CONFIG_CONTENT": "[]"})

        with pytest.raises(ValueError, match="must hold a JSON object"):
            build_safe_env(cfg, {"PATH": "/usr/bin"})

    def test_a_managed_engine_with_an_adapter_gets_the_managed_bin_after_node_and_before_the_system_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, adapter_engine: DriverSpec
    ) -> None:
        monkeypatch.setenv(manager_module.TOOLCHAIN_DIR_ENV, str(tmp_path))
        node_bin = tmp_path / f"node-{manager_module.NODE_VERSION}" / "bin"
        node_bin.mkdir(parents=True)
        (tmp_path / "bin").mkdir()
        cfg = RuntimeConfig(backend_type="acp", command=str(tmp_path / "bin" / "relay"))

        env = build_safe_env(cfg, {"PATH": "/usr/bin:/bin"})

        assert env["PATH"] == f"{node_bin}{os.pathsep}{tmp_path / 'bin'}{os.pathsep}/usr/bin:/bin"

    def test_a_managed_engine_without_an_adapter_keeps_its_path_and_only_gets_node(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, adapter_engine: DriverSpec
    ) -> None:
        monkeypatch.setenv(manager_module.TOOLCHAIN_DIR_ENV, str(tmp_path))
        node_bin = tmp_path / f"node-{manager_module.NODE_VERSION}" / "bin"
        node_bin.mkdir(parents=True)
        (tmp_path / "bin").mkdir()

        managed = build_safe_env(
            RuntimeConfig(backend_type="acp", command=str(tmp_path / "bin" / "gemini")), {"PATH": "/usr/bin:/bin"}
        )
        unmanaged_adapter = build_safe_env(
            RuntimeConfig(backend_type="acp", command="relay"), {"PATH": "/usr/bin:/bin"}
        )

        assert managed["PATH"] == f"{node_bin}{os.pathsep}/usr/bin:/bin"
        assert unmanaged_adapter["PATH"] == "/usr/bin:/bin"
