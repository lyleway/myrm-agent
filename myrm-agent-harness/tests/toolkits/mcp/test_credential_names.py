"""Credential-name rules: the names whose plaintext values the static MCP scan blocks."""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.mcp.security import (
    MCPConfigSnapshot,
    is_credential_env_name,
    is_credential_header_name,
    scan_mcp_config,
)

PLAINTEXT = "plaintext-value-1234567890"

# (name, holds a credential): matching is case-insensitive and by substring.
ENV_NAMES = [
    ("GITHUB_TOKEN", True),
    ("API_KEY", True),
    ("DB_PASSWORD", True),
    ("CLIENT_SECRET", True),
    ("SERVICE_CREDENTIALS", True),
    ("apikey", True),
    ("Token", True),
    ("x_Auth_TOKEN_v2", True),
    ("LOG_LEVEL", False),
    ("REGION", False),
    ("BASE_URL", False),
    ("WORKSPACE_DIR", False),
    ("ACME_MODE", False),
]
HEADER_NAMES = [
    ("Authorization", True),
    ("X-API-Key", True),
    ("X-Apikey", True),
    ("X-Auth-Token", True),
    ("X-Client-Secret", True),
    ("proxy-AUTHORIZATION", True),
    ("X-Region", False),
    ("X-Api-Version", False),
    ("Accept-Language", False),
]


def _scan_blocks_plaintext(config: MCPConfigSnapshot) -> bool:
    return any(finding.threat_type == "hardcoded_secret" for finding in scan_mcp_config(config).findings)


@pytest.mark.parametrize(("name", "holds_credential"), ENV_NAMES)
def test_the_scan_blocks_a_plaintext_env_value_exactly_when_the_name_holds_a_credential(
    name: str, holds_credential: bool
) -> None:
    config = MCPConfigSnapshot(
        name="acme",
        type="stdio",
        command="npx",
        args=("-y", "@acme/mcp@1.2.3"),
        extra_params={"env": {name: PLAINTEXT}},
    )

    assert is_credential_env_name(name) is holds_credential
    assert _scan_blocks_plaintext(config) is holds_credential


@pytest.mark.parametrize(("name", "holds_credential"), HEADER_NAMES)
def test_the_scan_blocks_a_plaintext_header_value_exactly_when_the_name_holds_a_credential(
    name: str, holds_credential: bool
) -> None:
    config = MCPConfigSnapshot(
        name="acme", type="streamable_http", url="https://mcp.acme.dev/mcp", headers={name: PLAINTEXT}
    )

    assert is_credential_header_name(name) is holds_credential
    assert _scan_blocks_plaintext(config) is holds_credential
