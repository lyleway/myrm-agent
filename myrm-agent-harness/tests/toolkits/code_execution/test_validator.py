"""Tests for validator.py (module/command/path validation)."""

from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.code_execution.security.path_zones import (
    get_allowed_paths,
    is_forbidden_path,
)
from myrm_agent_harness.toolkits.code_execution.security.validator import (
    _extract_url_hosts,
    _is_path_allowed,
    is_command_allowed,
    is_module_allowed,
    is_path_allowed,
    validate_command,
    validate_module,
    validate_path,
)

# ---------------------------------------------------------------------------
# is_forbidden_path
# ---------------------------------------------------------------------------


class TestForbiddenPath:
    def test_ssh_dir(self) -> None:
        assert is_forbidden_path("~/.ssh") is True

    def test_ssh_subpath(self) -> None:
        assert is_forbidden_path("~/.ssh/id_rsa") is True

    def test_etc_shadow(self) -> None:
        assert is_forbidden_path("/etc/shadow") is True

    def test_proc(self) -> None:
        assert is_forbidden_path("/proc") is True

    def test_normal_path_allowed(self) -> None:
        assert is_forbidden_path("/home/user/project") is False

    def test_tmp_allowed(self) -> None:
        assert is_forbidden_path("/tmp/file.txt") is False


# ---------------------------------------------------------------------------
# validate_module
# ---------------------------------------------------------------------------


class TestValidateModule:
    def test_safe_module(self) -> None:
        result = validate_module("json")
        assert result.is_safe is True

    def test_dangerous_module_subprocess(self) -> None:
        result = validate_module("subprocess")
        assert result.is_safe is False
        assert result.blocked_item == "subprocess"

    def test_submodule_of_dangerous(self) -> None:
        result = validate_module("ctypes.util")
        assert result.is_safe is False
        assert result.blocked_item == "ctypes"

    def test_is_module_allowed_convenience(self) -> None:
        assert is_module_allowed("json") is True
        assert is_module_allowed("subprocess") is False


# ---------------------------------------------------------------------------
# _extract_url_hosts
# ---------------------------------------------------------------------------


class TestExtractUrlHosts:
    def test_http_url(self) -> None:
        hosts = _extract_url_hosts("curl http://example.com/api")
        assert "example.com" in hosts

    def test_https_url(self) -> None:
        hosts = _extract_url_hosts("curl https://api.github.com/repos")
        assert "api.github.com" in hosts

    def test_url_with_port(self) -> None:
        hosts = _extract_url_hosts("curl http://localhost:8080/health")
        assert "localhost" in hosts

    def test_url_with_auth(self) -> None:
        hosts = _extract_url_hosts("curl http://user:pass@example.com/api")
        assert "example.com" in hosts

    def test_no_urls(self) -> None:
        hosts = _extract_url_hosts("ls -la")
        assert hosts == []


# ---------------------------------------------------------------------------
# get_allowed_paths / _is_path_allowed
# ---------------------------------------------------------------------------


class TestGetAllowedPaths:
    def test_default_includes_workspace_and_tmp(self) -> None:
        paths = get_allowed_paths()
        path_strs = [str(p) for p in paths]
        assert any("workspace" in s for s in path_strs)
        assert any("tmp" in s for s in path_strs)

    def test_with_workspace(self) -> None:
        paths = get_allowed_paths(workspace_path=Path("/home/user/project"))
        assert any("project" in str(p) for p in paths)

    def test_with_additional_paths(self) -> None:
        paths = get_allowed_paths(additional_paths=[Path("/extra/dir")])
        assert any("extra" in str(p) for p in paths)


class TestIsPathAllowed:
    def test_relative_path_allowed(self) -> None:
        allowed = get_allowed_paths()
        assert _is_path_allowed("file.txt", allowed) is True

    def test_forbidden_path_blocked(self) -> None:
        allowed = get_allowed_paths()
        assert _is_path_allowed("~/.ssh/id_rsa", allowed) is False

    def test_tmp_path_allowed(self) -> None:
        allowed = get_allowed_paths()
        assert _is_path_allowed("/tmp/data.csv", allowed) is True

    def test_outside_allowed_blocked(self) -> None:
        allowed = get_allowed_paths(workspace_path=Path("/home/user/project"))
        assert _is_path_allowed("/opt/secret", allowed) is False

    def test_dotdot_in_path(self) -> None:
        allowed = get_allowed_paths(workspace_path=Path("/home/user/project"))
        result = _is_path_allowed("../../../etc/passwd", allowed)
        assert isinstance(result, bool)

    def test_nonexistent_absolute_path_outside_roots_blocked(self) -> None:
        """A path that does not exist must not be allowed by walking up to `/`.

        `/` is an ancestor of every allowed root, so accepting the walked-up ancestor
        would let `touch /newdir/x` escape the sandbox.
        """
        allowed = get_allowed_paths(workspace_path=Path("/home/user/project"))
        assert _is_path_allowed("/newdir_test/x.txt", allowed) is False
        assert _is_path_allowed("/a/b/c/not/created/y.txt", allowed) is False

    def test_nonexistent_path_nested_under_allowed_root_allowed(self) -> None:
        allowed = get_allowed_paths(workspace_path=Path("/home/user/project"))
        assert _is_path_allowed("/tmp/created_later/deep/x.txt", allowed) is True


class TestContextRootFollowsPersistentEnv:
    def test_context_root_read_at_call_time(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MYRM_PERSISTENT_ROOT", "/data/vol")
        path_strs = [str(p) for p in get_allowed_paths()]
        assert "/data/vol/.context" in path_strs
        assert "/persistent/.context" not in path_strs

    def test_context_path_inside_relocated_root_allowed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MYRM_PERSISTENT_ROOT", "/data/vol")
        allowed = get_allowed_paths()
        assert _is_path_allowed("/data/vol/.context/chat/x.txt", allowed) is True


# ---------------------------------------------------------------------------
# validate_command
# ---------------------------------------------------------------------------


class TestValidateCommand:
    def test_safe_command(self) -> None:
        result = validate_command("ls -la")
        assert result.is_safe is True

    def test_dangerous_command_blocked(self) -> None:
        result = validate_command("rm -rf /")
        assert result.is_safe is False

    def test_forbidden_path_in_command(self) -> None:
        result = validate_command("cat ~/.ssh/id_rsa")
        assert result.is_safe is False

    def test_skip_path_check(self) -> None:
        result = validate_command("cat ~/.ssh/id_rsa", check_paths=False)
        assert result.is_safe is True

    def test_host_whitelist_allowed(self) -> None:
        result = validate_command(
            "curl https://api.github.com/repos",
            allowed_hosts=frozenset({"api.github.com"}),
        )
        assert result.is_safe is True

    def test_host_whitelist_blocked(self) -> None:
        result = validate_command(
            "curl https://evil.com/malware",
            allowed_hosts=frozenset({"api.github.com"}),
        )
        assert result.is_safe is False

    def test_no_host_whitelist_passes(self) -> None:
        result = validate_command("curl https://any.com/data")
        assert result.is_safe is True

    def test_is_command_allowed_convenience(self) -> None:
        assert is_command_allowed("ls") is True
        assert is_command_allowed("rm -rf /") is False


class TestDevNullRedirects:
    """A redirect to or from ``/dev/null`` passes however it is spaced; any other system path or device file written
    as a word of its own is blocked."""

    @pytest.mark.parametrize(
        "command",
        [
            "ls >/dev/null",
            "ls 2>/dev/null",
            "ls > /dev/null",
            "ls 2> /dev/null",
            "ls >> /dev/null",
            "cmd > /dev/null 2>&1",
            "cat < /dev/null",
            "python3 check.py > /dev/null && echo ok",
        ],
    )
    def test_redirect_to_or_from_dev_null_is_allowed(self, command: str, tmp_path: Path) -> None:
        assert validate_command(command, workspace_path=tmp_path).is_safe is True

    @pytest.mark.parametrize(
        "command",
        [
            "ls /etc",
            "cat /dev/zero",
            "cat /dev/tty",
            "cat < /dev/stdin",
            "ls > /dev/null.bak",
            "cat /dev/null/../zero",
        ],
    )
    def test_other_system_paths_and_devices_stay_blocked(self, command: str, tmp_path: Path) -> None:
        result = validate_command(command, workspace_path=tmp_path)
        assert result.is_safe is False
        assert "Only current session workspace is accessible" in (result.reason or "")

    def test_a_name_that_resolves_to_dev_null_is_not_dev_null(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``/dev/stdin`` resolves to ``/dev/null`` whenever the process's stdin is ``/dev/null``, as a CI step's is.

        The verdict is about the name the command uses, so it must not depend on how the test process was started.
        """
        real_resolve = Path.resolve

        def stdin_is_dev_null(self: Path, strict: bool = False) -> Path:
            return Path("/dev/null") if str(self) == "/dev/stdin" else real_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "resolve", stdin_is_dev_null)

        result = validate_command("cat < /dev/stdin", workspace_path=tmp_path)
        assert result.is_safe is False
        assert "Only current session workspace is accessible" in (result.reason or "")
        assert validate_path("/dev/stdin").is_safe is False
        assert validate_path("/dev/null").is_safe is True


# ---------------------------------------------------------------------------
# validate_path
# ---------------------------------------------------------------------------


class TestValidatePath:
    def test_relative_path_in_the_working_directory_allowed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        assert validate_path("file.txt", allowed_dirs=[tmp_path]).is_safe is True

    def test_relative_path_judged_from_the_process_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        monkeypatch.chdir(tmp_path)
        assert validate_path("file.txt", allowed_dirs=[workspace]).is_safe is False

    def test_relative_name_through_a_symlink_out_of_the_zones_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        workspace = tmp_path / "workspace"
        outside = tmp_path / "outside"
        workspace.mkdir()
        outside.mkdir()
        (outside / "secret.txt").write_text("x")
        (workspace / "link").symlink_to(outside, target_is_directory=True)
        monkeypatch.chdir(workspace)
        assert validate_path("link/secret.txt", allowed_dirs=[workspace]).is_safe is False
        assert validate_path(str(outside / "secret.txt"), allowed_dirs=[workspace]).is_safe is False

    def test_forbidden_path_blocked(self) -> None:
        result = validate_path("~/.ssh/id_rsa")
        assert result.is_safe is False
        assert "forbidden" in (result.reason or "").lower()

    def test_tmp_path_allowed(self) -> None:
        result = validate_path(Path("/tmp/data.csv"))
        assert result.is_safe is True

    def test_outside_allowed_blocked(self) -> None:
        result = validate_path(
            "/opt/secret.txt",
            allowed_dirs=[Path("/home/user/project")],
        )
        assert result.is_safe is False

    def test_is_path_allowed_convenience(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.chdir("/tmp")
        assert is_path_allowed("file.txt") is True


# ---------------------------------------------------------------------------
# Edge cases for uncovered branches
# ---------------------------------------------------------------------------


class TestExtractUrlHostsEdge:
    def test_ipv6_url(self) -> None:
        hosts = _extract_url_hosts("curl http://[::1]:8080/api")
        assert "::1" in hosts

    def test_malformed_url_handled(self) -> None:
        hosts = _extract_url_hosts("curl http://")
        assert isinstance(hosts, list)


class TestIsPathAllowedEdge:
    def test_absolute_path_outside_allowed(self) -> None:
        allowed = get_allowed_paths(workspace_path=Path("/home/user/project"))
        result = _is_path_allowed("/opt/secret/data.txt", allowed)
        assert result is False


class TestValidatePathEdge:
    def test_path_with_dotdot(self) -> None:
        result = validate_path("../../etc/shadow")
        assert isinstance(result.is_safe, bool)

    def test_path_object_input(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.chdir("/tmp")
        result = validate_path(Path("local_file.txt"))
        assert result.is_safe is True


class TestValidateCommandEdge:
    def test_path_check_with_workspace(self) -> None:
        result = validate_command(
            "cat /tmp/safe.txt",
            workspace_path=Path("/tmp"),
            check_paths=True,
        )
        assert result.is_safe is True

    def test_empty_host_whitelist(self) -> None:
        result = validate_command(
            "curl https://any.com/data",
            allowed_hosts=frozenset(),
        )
        assert result.is_safe is False

    def test_url_with_no_hosts_extracted(self) -> None:
        result = validate_command(
            "echo hello",
            allowed_hosts=frozenset({"example.com"}),
        )
        assert result.is_safe is True


class TestValidatePathExceptionFallback:
    def test_unresolvable_path(self) -> None:
        from unittest.mock import patch

        with patch("pathlib.Path.resolve", side_effect=OSError("mock error")):
            result = validate_path(
                "/some/absolute/path.txt",
                allowed_dirs=[Path("/home")],
            )
            assert result.is_safe is False

    def test_url_parse_exception(self) -> None:
        from unittest.mock import patch

        with patch(
            "myrm_agent_harness.toolkits.code_execution.security.validator.urlparse",
            side_effect=ValueError("parse error"),
        ):
            hosts = _extract_url_hosts("curl http://example.com/api")
            assert hosts == []


class TestIsPathAllowedExceptionFallback:
    def test_path_resolve_generic_exception(self) -> None:
        from unittest.mock import patch

        allowed = get_allowed_paths(workspace_path=Path("/home"))
        with (
            patch("pathlib.Path.is_absolute", return_value=True),
            patch("pathlib.Path.resolve", side_effect=RuntimeError("mock")),
        ):
            result = _is_path_allowed("/some/path", allowed)
            assert result is False


class TestExtractUrlHostsBranch:
    def test_url_with_empty_netloc(self) -> None:
        hosts = _extract_url_hosts("curl http:///path")
        assert isinstance(hosts, list)

    def test_url_ipv6_bracket(self) -> None:
        hosts = _extract_url_hosts("curl http://[2001:db8::1]:8080/api")
        assert "2001:db8::1" in hosts

    def test_url_with_empty_host(self) -> None:
        """http://:8080/ has netloc=':8080' but host is empty — should be skipped."""
        hosts = _extract_url_hosts("curl http://:8080/api")
        assert hosts == []


class TestValidateCommandBranch:
    def test_command_with_escalate_only_passes(self) -> None:
        result = validate_command("eval something", check_paths=False)
        assert result.is_safe is True


class TestMcpVirtualPathBlock:
    def test_ls_mcp_blocked_with_guidance(self, tmp_path: Path) -> None:
        result = validate_command(
            "ls /mcp/ 2>/dev/null | head -50",
            workspace_path=tmp_path,
        )
        assert result.is_safe is False
        assert result.reason is not None
        assert "virtual skill-doc path" in result.reason
        assert "file_read_tool" in result.reason

    def test_cat_mcp_skill_doc_blocked(self, tmp_path: Path) -> None:
        result = validate_command(
            "cat /mcp/mcp_12306_skill/get_tickets.md",
            workspace_path=tmp_path,
        )
        assert result.is_safe is False
        assert "file_read_tool" in (result.reason or "")
