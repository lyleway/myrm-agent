"""Each real CLI's own login, started the way a person starts it: in a terminal, as a named account.

The login command of a profile runs in a real pseudo terminal, with an isolated home and no credentials, and the test
judges what the CLI shows: the step that needs the person (the sign-in link a browser is opened with, or the CLI's own
menu of sign-in methods). A release that moves the login to another host, stops asking in a terminal, or keeps its state
somewhere the account variables do not reach, fails here and not in front of a user. Nothing is logged in to and no
model is asked, so the same run works on every platform the host supports.

Run with ``-m integration``. A CLI that is not installed skips its test, unless ``MYRM_CONTRACT_REQUIRE_CLIS`` names it.
"""

from __future__ import annotations

import asyncio
import os
import re
import stat
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.auth import terminal_login
from myrm_agent_harness.toolkits.acp.drivers import all_drivers, driver_for
from myrm_agent_harness.toolkits.terminal import Terminal, TerminalSize, open_terminal
from tests.toolkits.acp.cli_contract import cli_binary

pytestmark = pytest.mark.integration

# What each CLI shows when its login has nobody to ask yet. Claude, Codex and Kimi print the sign-in link; Gemini and Qwen
# draw their own menu of sign-in methods, OpenCode opens its integrations screen, whose first frame is the prompt, and
# Pi starts with a warning that no model is available, which names the ``/login`` it is signed in by.
_PROMPTS: dict[str, re.Pattern[str]] = {
    "claude": re.compile(r"https://claude\.ai/oauth/authorize\S+"),
    "codex": re.compile(r"https://auth\.openai\.com/oauth/authorize\S+"),
    "gemini": re.compile(r"authenticat", re.IGNORECASE),
    "kimi": re.compile(r"https://www\.kimi\.com/code/authorize_device\S+"),
    "opencode": re.compile(r"Connect an integration"),
    "pi": re.compile(r"No\s*models\s*available"),
    "qwen": re.compile(r"Connect a Provider"),
}
# What a CLI keeps in a home of the user's when nothing relocates it.
_CLI_HOMES = (".claude", ".claude.json", ".codex", ".gemini", ".kimi-code", ".local/share/opencode", ".pi", ".qwen")
# A cold start of a Node CLI on a loaded runner is slow; a CLI that shows nothing in this time has failed.
_PROMPT_SECONDS = 90.0
_ESCAPE_SEQUENCES = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][0-9A-Za-z]|\x1b[=>]"
)


def _without_browser(directory: Path) -> str:
    """A directory with stand-ins for the programs that open a browser, so a local run does not open one."""
    directory.mkdir()
    for name in ("open", "xdg-open"):
        stand_in = directory / name
        stand_in.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        stand_in.chmod(stand_in.stat().st_mode | stat.S_IXUSR)
    return str(directory)


async def _shown(terminal: Terminal, prompt: re.Pattern[str]) -> str:
    """Everything the terminal shows until ``prompt`` appears, with the escape sequences taken out."""
    text = ""
    try:
        async with asyncio.timeout(_PROMPT_SECONDS):
            while prompt.search(text) is None:
                chunk = await terminal.read()
                if not chunk:
                    pytest.fail(f"the login ended before it showed {prompt.pattern!r}: {text[-600:]!r}")
                text = _ESCAPE_SEQUENCES.sub("", text + chunk.decode("utf-8", errors="replace"))
    except TimeoutError:
        pytest.fail(f"the login did not show {prompt.pattern!r} in {_PROMPT_SECONDS:.0f}s: {text[-600:]!r}")
    return text


@pytest.mark.parametrize("backend", [spec.backend for spec in all_drivers()])
async def test_the_login_of_a_cli_reaches_its_prompt_in_a_terminal_and_stays_in_the_account(
    backend: str, tmp_path: Path
) -> None:
    assert backend in _PROMPTS, f"an agent is admitted with the prompt its login shows: add {backend} to _PROMPTS"
    binary = cli_binary(backend)
    profile = driver_for(backend)
    assert profile is not None
    process_home = tmp_path / "process-home"
    account_home = tmp_path / "account"
    process_home.mkdir()
    account_home.mkdir()
    login = terminal_login(profile, binary, account_home=account_home)
    search_path = (
        os.environ["PATH"] if os.name == "nt" else f"{_without_browser(tmp_path / 'bin')}:{os.environ['PATH']}"
    )
    if login.path_prefix is not None:
        search_path = login.path_prefix + os.pathsep + search_path
    env = {
        **os.environ,
        "PATH": search_path,
        "HOME": str(process_home),
        "USERPROFILE": str(process_home),
        **dict(login.env),
    }

    terminal = await open_terminal(
        [binary, *login.argv[1:]], cwd=tmp_path, env=env, size=TerminalSize(columns=100, rows=30)
    )
    try:
        await _shown(terminal, _PROMPTS[backend])
    finally:
        await terminal.close(grace_seconds=5.0)

    assert terminal.returncode is not None, "closing the terminal ends the login"
    assert not [name for name in _CLI_HOMES if (process_home / name).exists()], (
        "the login kept its state outside the account"
    )
