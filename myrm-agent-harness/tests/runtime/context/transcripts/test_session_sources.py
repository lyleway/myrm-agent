"""Which agents keep conversations a host may read, and whose home a source reads."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from myrm_agent_harness.runtime.context.transcripts.acp_sessions import AcpSessionSource
from myrm_agent_harness.runtime.context.transcripts.claude_sessions import ClaudeSessionSource
from myrm_agent_harness.runtime.context.transcripts.codex_sessions import CodexSessionSource
from myrm_agent_harness.runtime.context.transcripts.session_sources import open_session_source
from myrm_agent_harness.toolkits.acp.types import RuntimeConfig


def _write_session(home: Path, session_id: str, prompt: str) -> None:
    folder = home / "projects" / "-Users-dev-app"
    folder.mkdir(parents=True)
    entry = {"type": "user", "uuid": "u", "cwd": "/Users/dev/app", "message": {"role": "user", "content": prompt}}
    (folder / f"{session_id}.jsonl").write_text(json.dumps(entry) + "\n")


async def test_claude_code_is_read_from_the_home_of_the_account_the_agent_runs_as(tmp_path: Path) -> None:
    account = tmp_path / "work-account"
    _write_session(account, "mine", "asked as the work account")
    _write_session(tmp_path / "default-home" / ".claude", "default", "asked as nobody in particular")
    config = RuntimeConfig(backend_type="cli", command="/usr/local/bin/claude", account_home=str(account))

    source = open_session_source("claude", config)

    assert isinstance(source, ClaudeSessionSource)
    assert [s.session_id for s in (await source.list_sessions()).sessions] == ["mine"]


def test_codex_is_read_through_its_own_app_server() -> None:
    config = RuntimeConfig(backend_type="app_server", command="/usr/local/bin/codex")

    assert isinstance(open_session_source("codex", config), CodexSessionSource)


def test_only_an_acp_agent_has_to_be_told_the_folder_of_a_conversation(tmp_path: Path) -> None:
    claude = open_session_source(
        "claude", RuntimeConfig(backend_type="cli", command="/usr/local/bin/claude", account_home=str(tmp_path))
    )
    codex = open_session_source("codex", RuntimeConfig(backend_type="app_server", command="/usr/local/bin/codex"))
    qwen = open_session_source("qwen", RuntimeConfig(backend_type="acp", command="/usr/local/bin/qwen"))

    assert claude is not None
    assert codex is not None
    assert qwen is not None
    assert (claude.needs_folder, codex.needs_folder, qwen.needs_folder) == (False, False, True)


@pytest.mark.parametrize("command", ["/usr/local/bin/gemini", "/usr/local/bin/qwen", "/opt/opencode"])
def test_an_acp_agent_is_read_through_its_own_session_list(command: str) -> None:
    config = RuntimeConfig(backend_type="acp", command=command)

    assert isinstance(open_session_source("agent", config), AcpSessionSource)


@pytest.mark.parametrize(
    "config",
    [
        RuntimeConfig(backend_type="acp"),
        RuntimeConfig(backend_type="cli", command="/opt/my-agent"),
        RuntimeConfig(backend_type="cli", command="/opt/claude-wrapper"),
    ],
    ids=["no command", "a CLI that is not Claude Code", "an adapter that only carries a name"],
)
def test_an_agent_that_keeps_no_conversation_a_host_may_read_has_no_source(config: RuntimeConfig) -> None:
    assert open_session_source("agent", config) is None


@pytest.mark.parametrize("command", ["pi-acp", "/usr/local/bin/pi-acp"])
def test_an_agent_whose_adapter_index_every_account_shares_has_no_source(command: str) -> None:
    """Reading Pi's conversations would spawn it outside the ask-proof gate, and record them with no account."""
    assert open_session_source("pi", RuntimeConfig(backend_type="acp", command=command)) is None
