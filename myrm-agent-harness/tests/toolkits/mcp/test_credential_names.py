"""The static MCP scan's hardcoded-secret finding: the names it fires for, and what it tells the user to do."""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.mcp.security import (
    MCPConfigSnapshot,
    MCPScanFinding,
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


def _env_config(name: str) -> MCPConfigSnapshot:
    return MCPConfigSnapshot(
        name="acme",
        type="stdio",
        command="npx",
        args=("-y", "@acme/mcp@1.2.3"),
        extra_params={"env": {name: PLAINTEXT}},
    )


def _header_config(name: str) -> MCPConfigSnapshot:
    return MCPConfigSnapshot(
        name="acme", type="streamable_http", url="https://mcp.acme.dev/mcp", headers={name: PLAINTEXT}
    )


def _hardcoded_secret_findings(config: MCPConfigSnapshot) -> list[MCPScanFinding]:
    return [finding for finding in scan_mcp_config(config).findings if finding.threat_type == "hardcoded_secret"]


@pytest.mark.parametrize(("name", "holds_credential"), ENV_NAMES)
def test_the_scan_blocks_a_plaintext_env_value_exactly_when_the_name_holds_a_credential(
    name: str, holds_credential: bool
) -> None:
    assert is_credential_env_name(name) is holds_credential
    assert bool(_hardcoded_secret_findings(_env_config(name))) is holds_credential


@pytest.mark.parametrize(("name", "holds_credential"), HEADER_NAMES)
def test_the_scan_blocks_a_plaintext_header_value_exactly_when_the_name_holds_a_credential(
    name: str, holds_credential: bool
) -> None:
    assert is_credential_header_name(name) is holds_credential
    assert bool(_hardcoded_secret_findings(_header_config(name))) is holds_credential


@pytest.mark.parametrize("config", [_env_config("API_KEY"), _header_config("Authorization")], ids=["env", "header"])
def test_the_finding_tells_the_user_to_use_a_secret_reference_written_as_the_vault_syntax(
    config: MCPConfigSnapshot,
) -> None:
    [finding] = _hardcoded_secret_findings(config)

    assert "{{secret:KEY}}" in finding.description
    # "{{secret:KEY}}" is a substring of an over-escaped "{{{{secret:KEY}}}}", so the escaping is checked on its own.
    assert "{{{{" not in finding.description
    assert "}}}}" not in finding.description
