"""``resolve_acp_args`` and ``effective_transport``: how a known agent is driven, from its contract.

A known ACP agent starts with its contract's entry args and without the configured flags that let it skip asking, as
its adapter when the contract names one; every other command, a wrapper that merely carries an agent's name included,
keeps its args exactly as configured.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.acp.drivers import (
    DriverSpec,
    cli_launch_args,
    effective_transport,
    resolve_acp_args,
    resolve_cli_args,
)
from tests.toolkits.acp.host_paths import absolute

_CONTRACT = ["--acp", "--approval-mode", "default"]
_ACP_AGENTS = ["gemini", "qwen"]
# The entry args each known ACP agent starts with.
_ENTRY = {"gemini": _CONTRACT, "qwen": _CONTRACT, "kimi": ["acp"], "opencode": ["acp"]}


@pytest.mark.parametrize("agent", sorted(_ENTRY))
def test_a_known_acp_agent_starts_with_its_contract_args(agent: str) -> None:
    launch = resolve_acp_args(agent, [])

    assert launch.args == _ENTRY[agent]
    assert launch.dropped == []


@pytest.mark.parametrize("agent", _ACP_AGENTS)
@pytest.mark.parametrize(
    ("configured", "kept", "dropped"),
    [
        (["--yolo"], [], ["--yolo"]),
        (["-y"], [], ["-y"]),
        (["--approval-mode", "yolo"], [], ["--approval-mode", "yolo"]),
        (["--approval-mode=auto_edit"], [], ["--approval-mode=auto_edit"]),
        (["--model", "m", "--yolo", "-c", "a=1"], ["--model", "m", "-c", "a=1"], ["--yolo"]),
    ],
)
def test_the_flags_that_skip_asking_are_dropped_and_named(
    agent: str, configured: list[str], kept: list[str], dropped: list[str]
) -> None:
    launch = resolve_acp_args(agent, configured)

    assert launch.args == [*_CONTRACT, *kept]
    assert launch.dropped == dropped


@pytest.mark.parametrize(
    ("agent", "configured", "kept", "dropped"),
    [
        ("kimi", ["--yolo", "--model", "m"], ["--model", "m"], ["--yolo"]),
        ("kimi", ["--auto-approve"], [], ["--auto-approve"]),
        (
            "opencode",
            ["--dangerously-skip-permissions", "-c", "a=1"],
            ["-c", "a=1"],
            ["--dangerously-skip-permissions"],
        ),
        ("opencode", ["--yolo"], [], ["--yolo"]),
    ],
)
def test_kimi_and_opencode_drop_the_flags_that_skip_asking(
    agent: str, configured: list[str], kept: list[str], dropped: list[str]
) -> None:
    launch = resolve_acp_args(agent, configured)

    assert launch.args == [*_ENTRY[agent], *kept]
    assert launch.dropped == dropped


@pytest.mark.parametrize("sandbox", [["-s"], ["--sandbox=true"], ["--sandbox"]])
def test_an_agents_own_sandbox_toggle_is_not_an_approval_flag(sandbox: list[str]) -> None:
    assert resolve_acp_args("gemini", sandbox).args == [*_CONTRACT, *sandbox]


@pytest.mark.parametrize("agent", _ACP_AGENTS)
def test_the_args_an_older_cli_preset_stored_stay(agent: str) -> None:
    """Both real agents start with them (``test_real_acp_session_mode``), so stored configs need no migration."""
    launch = resolve_acp_args(agent, ["--output-format", "stream-json"])

    assert launch.args == [*_CONTRACT, "--output-format", "stream-json"]
    assert launch.dropped == []


@pytest.mark.parametrize("command", ["gemini", "/opt/node/bin/gemini", "gemini.cmd", "GEMINI"])
def test_the_executable_name_decides_wherever_the_agent_lives(command: str) -> None:
    assert resolve_acp_args(command, ["--yolo"]).args == _CONTRACT


@pytest.mark.parametrize("agent", sorted(_ENTRY))
def test_a_configured_entry_flag_is_not_repeated(agent: str) -> None:
    assert resolve_acp_args(agent, _ENTRY[agent][:1]).args == _ENTRY[agent]


@pytest.mark.parametrize("command", ["my-agent", "claude-code-acp", "gemini-wrapper", "codex-acp", "claude", "codex"])
def test_any_other_command_keeps_its_args(command: str) -> None:
    configured = ["--yolo", "--approval-mode", "yolo", "--acp"]

    launch = resolve_acp_args(command, configured)

    assert launch.args == configured
    assert launch.dropped == []


@pytest.mark.parametrize("command", ["gemini", absolute("opt", "node", "bin", "gemini"), "gemini.cmd", "my-agent"])
def test_an_agent_without_an_adapter_is_started_as_configured(command: str) -> None:
    assert resolve_acp_args(command, []).executable == command


class TestAnAgentReachedThroughAnAdapter:
    """The command that names the agent starts the adapter beside it: the adapter is what speaks ACP."""

    @pytest.mark.parametrize(
        ("command", "executable"),
        [
            ("relay", "relay-acp"),
            ("RELAY", "relay-acp"),
            ("relay.cmd", "relay-acp.cmd"),
            (absolute("opt", "bin", "relay"), absolute("opt", "bin", "relay-acp")),
            (absolute("opt", "bin", "relay.exe"), absolute("opt", "bin", "relay-acp.exe")),
        ],
    )
    def test_the_command_that_names_the_agent_starts_the_adapter_beside_it(
        self, adapter_engine: DriverSpec, command: str, executable: str
    ) -> None:
        assert resolve_acp_args(command, []).executable == executable

    @pytest.mark.parametrize("command", ["relay-acp", absolute("opt", "bin", "relay-acp"), "relay-acp.cmd"])
    def test_the_command_that_names_the_adapter_is_started_as_it_is(
        self, adapter_engine: DriverSpec, command: str
    ) -> None:
        assert resolve_acp_args(command, []).executable == command

    @pytest.mark.parametrize("command", ["relay", "relay-acp"])
    def test_the_flags_that_skip_asking_are_dropped_and_the_adapter_has_no_entry_args(
        self, adapter_engine: DriverSpec, command: str
    ) -> None:
        launch = resolve_acp_args(command, ["--yolo", "--images"])

        assert (launch.args, launch.dropped) == (["--images"], ["--yolo"])


def test_the_configured_list_is_not_modified() -> None:
    configured = ["--yolo", "--acp"]

    resolve_acp_args("gemini", configured)

    assert configured == ["--yolo", "--acp"]


@pytest.mark.parametrize(
    ("command", "configured", "expected"),
    [
        ("gemini", "cli", "acp"),
        ("/usr/local/bin/qwen", "cli", "acp"),
        ("gemini.cmd", "cli", "acp"),
        ("claude", "acp", "cli"),
        ("/opt/bin/codex", "acp", "app_server"),
        ("codex.cmd", "cli", "app_server"),
        ("codex-wrapper", "cli", "cli"),
        ("gemini-wrapper", "cli", "cli"),
        ("claude-code-acp", "acp", "acp"),
        ("my-agent", "acp", "acp"),
        ("my-agent", "cli", "cli"),
        (None, "acp", "acp"),
        # A value nobody recognises is the layer that stored it to report: only a known agent's contract replaces it.
        ("my-agent", "grpc", "grpc"),
        ("gemini", "grpc", "acp"),
        ("kimi", "cli", "acp"),
        ("/opt/bin/opencode", "cli", "acp"),
        ("opencode-wrapper", "cli", "cli"),
    ],
)
def test_a_known_agent_runs_over_its_contract_transport(command: str | None, configured: str, expected: str) -> None:
    assert effective_transport(command, configured) == expected


@pytest.mark.parametrize("command", [*_ENTRY, "codex", "gemini-wrapper"])
def test_the_cli_channel_does_not_own_an_agent_driven_another_way(command: str) -> None:
    configured = ["--foo", "bar"]

    assert resolve_cli_args(command, configured, "safe") == configured
    assert cli_launch_args(command) == []


def test_the_cli_channel_still_owns_the_permission_mode_of_a_cli_agent() -> None:
    resolved = resolve_cli_args("claude", ["--permission-mode", "bypassPermissions"], "safe")

    assert "bypassPermissions" not in resolved
    assert resolved.count("--permission-mode") == 1
