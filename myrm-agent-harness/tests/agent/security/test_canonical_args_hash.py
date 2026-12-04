"""Unit tests for canonical args hash computation."""

from myrm_agent_harness.agent.security.tool_registry import compute_canonical_args_hash
from myrm_agent_harness.core.security.tool_registry import TOOL_CANONICAL_PARAMS
from myrm_agent_harness.toolkits.web_fetch.web_fetch_agent_tools import _FullContentInput


class TestCanonicalArgsHash:
    """Test canonical args hash ignores LLM-generated auxiliary fields."""

    def test_bash_tool_ignores_reason(self):
        """Verify bash tool hash only depends on command, not reason."""
        args1: dict[str, object] = {"command": "ls -la /tmp", "reason": "列出 /tmp 目录内容及详细信息"}
        args2: dict[str, object] = {"command": "ls -la /tmp", "reason": "列出 /tmp 目录下的所有文件及详细信息"}
        args3: dict[str, object] = {"command": "ls -la /tmp", "reason": "Show all files in /tmp"}

        hash1 = compute_canonical_args_hash("bash_code_execute_tool", args1)
        hash2 = compute_canonical_args_hash("bash_code_execute_tool", args2)
        hash3 = compute_canonical_args_hash("bash_code_execute_tool", args3)

        assert hash1 == hash2 == hash3, "Hash should be identical for same command with different reasons"

    def test_bash_tool_different_commands_different_hash(self):
        """Verify different commands produce different hashes."""
        args1: dict[str, object] = {"command": "ls -la /tmp", "reason": "list files"}
        args2: dict[str, object] = {"command": "pwd", "reason": "list files"}

        hash1 = compute_canonical_args_hash("bash_code_execute_tool", args1)
        hash2 = compute_canonical_args_hash("bash_code_execute_tool", args2)

        assert hash1 != hash2, "Different commands should produce different hashes"

    def test_file_read_canonical_params(self):
        """Verify file_read_tool only hashes path."""
        args1: dict[str, object] = {"path": "/etc/hosts", "reason": "read hosts file", "extra": "ignored"}
        args2: dict[str, object] = {"path": "/etc/hosts", "description": "different desc"}

        hash1 = compute_canonical_args_hash("file_read_tool", args1)
        hash2 = compute_canonical_args_hash("file_read_tool", args2)

        assert hash1 == hash2, "Hash should ignore non-canonical params"

    def test_file_write_canonical_params(self):
        """Verify file_write_tool hashes path and content."""
        args1: dict[str, object] = {"path": "/tmp/test.txt", "content": "hello", "reason": "write file"}
        args2: dict[str, object] = {"path": "/tmp/test.txt", "content": "hello", "description": "different"}

        hash1 = compute_canonical_args_hash("file_write_tool", args1)
        hash2 = compute_canonical_args_hash("file_write_tool", args2)

        assert hash1 == hash2, "Hash should only depend on path and content"

        args3: dict[str, object] = {"path": "/tmp/test.txt", "content": "world"}
        hash3 = compute_canonical_args_hash("file_write_tool", args3)

        assert hash1 != hash3, "Different content should produce different hash"

    def test_browser_navigate_canonical_params(self):
        """Verify browser_navigate only hashes url."""
        args1: dict[str, object] = {"url": "https://example.com", "reason": "navigate to example"}
        args2: dict[str, object] = {"url": "https://example.com", "description": "open website"}

        hash1 = compute_canonical_args_hash("browser_navigate_tool", args1)
        hash2 = compute_canonical_args_hash("browser_navigate_tool", args2)

        assert hash1 == hash2, "Hash should only depend on url"

    def test_unknown_tool_uses_all_params(self):
        """Verify unknown tools hash all parameters as fallback."""
        args: dict[str, object] = {"param1": "value1", "param2": "value2"}

        hash1 = compute_canonical_args_hash("unknown_mcp_tool", args)
        hash2 = compute_canonical_args_hash("unknown_mcp_tool", args)

        assert hash1 == hash2, "Same args should produce same hash for unknown tools"

    def test_browser_interact_canonical_params(self):
        """Verify browser_interact hashes action, ref, and value."""
        args1: dict[str, object] = {"action": "fill", "ref": "123", "value": "test", "reason": "fill input"}
        args2: dict[str, object] = {"action": "fill", "ref": "123", "value": "test", "description": "different"}

        hash1 = compute_canonical_args_hash("browser_interact_tool", args1)
        hash2 = compute_canonical_args_hash("browser_interact_tool", args2)

        assert hash1 == hash2, "Hash should ignore auxiliary fields"

    def test_none_args_returns_none(self):
        """Verify None args returns None hash."""
        assert compute_canonical_args_hash("bash_code_execute_tool", None) is None

    def test_empty_canonical_params_hashes_all(self):
        """Verify tools with empty canonical params list hash all params."""
        args: dict[str, object] = {"param": "value", "reason": "test"}

        hash1 = compute_canonical_args_hash("browser_snapshot_tool", args)

        assert hash1 is not None, "Should hash all params when canonical list is empty"

    def test_hash_format(self):
        """Verify hash format is SHA256[:16]."""
        args: dict[str, object] = {"command": "echo hello"}
        hash_value = compute_canonical_args_hash("bash_code_execute_tool", args)

        assert hash_value is not None
        assert len(hash_value) == 16, "Hash should be 16 characters (SHA256[:16])"
        assert all(c in "0123456789abcdef" for c in hash_value), "Hash should be hex string"

    def test_hash_deterministic(self):
        """Verify hash is deterministic across multiple calls."""
        args: dict[str, object] = {"command": "ls -la", "reason": "list files"}

        hashes = [compute_canonical_args_hash("bash_code_execute_tool", args) for _ in range(100)]

        assert len(set(hashes)) == 1, "Hash should be deterministic"


class TestWebFetchCanonicalArgs:
    """The hash of a fetch is built from the argument the fetch actually receives: its page list."""

    def test_different_pages_have_different_hashes(self) -> None:
        """An allow-always for one page list must never match a call that reads other pages."""
        first = compute_canonical_args_hash("web_fetch_tool", {"urls": ["https://example.com/a"], "reason": "x"})
        other = compute_canonical_args_hash("web_fetch_tool", {"urls": ["https://example.org/b"], "reason": "x"})

        assert first != other

    def test_the_same_pages_hash_alike_whatever_the_auxiliary_fields(self) -> None:
        first = compute_canonical_args_hash("web_fetch_tool", {"urls": ["https://example.com/a"], "reason": "one"})
        second = compute_canonical_args_hash(
            "web_fetch_tool", {"urls": ["https://example.com/a"], "reason": "two", "unrelated": "ignored"}
        )

        assert first == second

    def test_every_canonical_parameter_is_an_argument_the_tool_receives(self) -> None:
        """A canonical name the tool does not take leaves the hash constant for every call."""
        assert set(TOOL_CANONICAL_PARAMS["web_fetch_tool"]) <= set(_FullContentInput.model_fields)
