"""``mcp.registry_url``: the one setting that names the MCP registry behind Settings → MCP → Registry.

Covers the default registry, the base-URL normalization and the rejection of anything that is not an http(s) URL.
"""

import pytest
from pydantic import ValidationError

from app.config.settings import McpSettings


def test_registry_url_defaults_to_the_github_registry(monkeypatch: pytest.MonkeyPatch) -> None:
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
def test_registry_url_is_a_base_without_trailing_slash(monkeypatch: pytest.MonkeyPatch, configured: str, expected: str) -> None:
    monkeypatch.setenv("MCP_REGISTRY_URL", configured)
    assert McpSettings().registry_url == expected


@pytest.mark.parametrize("configured", ["", "registry.example.test", "ftp://registry.example.test", "file:///etc/passwd"])
def test_registry_url_must_be_http_or_https(monkeypatch: pytest.MonkeyPatch, configured: str) -> None:
    monkeypatch.setenv("MCP_REGISTRY_URL", configured)
    with pytest.raises(ValidationError, match="MCP_REGISTRY_URL"):
        McpSettings()
