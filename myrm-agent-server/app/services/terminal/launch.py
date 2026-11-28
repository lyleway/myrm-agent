"""What a terminal runs: the user's shell in a workspace, or the login of an installed CLI.

[INPUT]
- myrm_agent_harness.api::EnvInheritPolicy, build_isolated_child_env (POS: what a child process inherits from the server)
- myrm_agent_harness.api.terminal::DEFAULT_TERM (POS: the terminal type a process on a pseudo terminal is told it runs on)
- myrm_agent_harness.toolkits.acp.auth::AccountError, cli_base_env (POS: the environment a CLI agent starts from, accounts)
- myrm_agent_harness.toolkits.acp.drivers::driver_for (POS: the contract of every known agent: its login command)
- app.platform_utils.deployment_capabilities::get_deployment_capabilities (POS: what this deployment is allowed to do)
- app.services.chat.effective_workspace::find_chat_workspace_root (POS: the workspace a chat's runs work in)
- app.services.external_agents.accounts::account_store (POS: the store of named accounts)
- app.services.external_agents.deployment_policy::blocked_backend (POS: whether the deployment runs an agent)
- app.services.external_agents.login_state::detected_executable (POS: which CLI an agent is on this machine)
- app.services.terminal.errors::LaunchFailure, TerminalLaunchError (POS: why a launch cannot be resolved)

[OUTPUT]
- Launch: the program, directory and environment of a terminal
- shell_launch: the user's own shell, in a chat's workspace or in the user's home
- login_launch: the login of an agent's CLI, in an account's home when one is named

[POS]
Everything a terminal's process is given, decided in one place so that the API layer only maps a failure to a status
code. The environment is the one the server hands every process it starts on the user's behalf (shared system and
toolchain variables, no secret): the terminal is the user's keyboard, not the server's, so what the server itself runs
on never reaches it.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from myrm_agent_harness.api import EnvInheritPolicy, build_isolated_child_env
from myrm_agent_harness.api.terminal import DEFAULT_TERM

from app.platform_utils.deployment_capabilities import get_deployment_capabilities
from app.services.chat.effective_workspace import find_chat_workspace_root
from app.services.external_agents.accounts import account_store
from app.services.external_agents.deployment_policy import blocked_backend
from app.services.external_agents.login_state import detected_executable
from app.services.terminal.errors import LaunchFailure, TerminalLaunchError

# The names under which a program learns which emulator it is in: the server's own are not this terminal's.
_EMULATOR_IDENTITY_VARS = ("TERM_PROGRAM", "TERM_PROGRAM_VERSION")
_SERVER_VENV_VARS = ("VIRTUAL_ENV", "VIRTUAL_ENV_PROMPT")
# A shell that exists to refuse a login is no shell for a terminal.
_REFUSING_SHELLS = frozenset({"nologin", "false"})
_LOCALE_VARS = ("LC_ALL", "LC_CTYPE", "LANG")
_UTF8_MARKERS = ("UTF-8", "UTF8")
_UTF8_LOCALE = "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"


@dataclass(frozen=True, slots=True)
class Launch:
    """The program a terminal runs, where, and with which whole environment."""

    argv: tuple[str, ...]
    cwd: Path
    env: Mapping[str, str]


async def shell_launch(chat_id: str | None) -> Launch:
    """The user's shell in the workspace of ``chat_id``, or in the user's home without a chat.

    Raises:
        TerminalLaunchError: the chat has no workspace directory yet, or this machine has no shell to run.
    """
    cwd = await _start_directory(chat_id)
    env = terminal_env(build_isolated_child_env(inherit_policy=EnvInheritPolicy.CORE))
    # The user's own agent for the user's own keystrokes: ``git push`` over SSH must find the keys the user loaded. The
    # variable is withheld from model-run commands, which a prompt could steer; nothing but a person types here.
    if ssh_agent := os.environ.get("SSH_AUTH_SOCK"):
        env["SSH_AUTH_SOCK"] = ssh_agent
    return Launch(argv=_shell_argv(), cwd=cwd, env=env)


async def _start_directory(chat_id: str | None) -> Path:
    if chat_id is None:
        return Path.home()
    found = await find_chat_workspace_root(chat_id)
    root = found.resolve() if found is not None else None
    if root is None or not root.is_dir():
        raise TerminalLaunchError(LaunchFailure.WORKSPACE_MISSING, "Workspace directory not found")
    return root


async def login_launch(backend: str, account: str | None, *, remote: bool) -> Launch:
    """The login of ``backend``'s installed CLI, in the home of ``account`` (the CLI's own home without one).

    ``remote``: the browser that signs in is on another machine than this server, so the CLI is asked for the login that
    works from there. The account is made first when the agent has none of that name.

    Raises:
        TerminalLaunchError: the agent is unknown, the deployment gives no subscription login or does not run the agent,
            the agent is not installed, or the account name is not one an account can have.
    """
    from myrm_agent_harness.toolkits.acp.auth import AccountError, cli_base_env
    from myrm_agent_harness.toolkits.acp.drivers import driver_for

    profile = driver_for(backend)
    if profile is None:
        raise TerminalLaunchError(LaunchFailure.UNKNOWN_BACKEND, f"Unknown external agent backend: {backend}")
    if not get_deployment_capabilities().allows_subscription_login:
        raise TerminalLaunchError(
            LaunchFailure.NOT_ALLOWED,
            "Subscription login is not available in hosted deployments. Configure an API key instead.",
        )
    if (blocked := blocked_backend(profile.backend)) is not None:
        raise TerminalLaunchError(LaunchFailure.NOT_ALLOWED, f"{blocked} is not available in hosted deployments.")
    executable = await detected_executable(profile.backend)
    if executable is None:
        raise TerminalLaunchError(LaunchFailure.NOT_INSTALLED, f"{profile.backend} is not installed")
    env = cli_base_env(executable, os.environ)
    if account is not None:
        try:
            env = account_store().ensure(profile.backend, account).env(env)
        except AccountError as exc:
            raise TerminalLaunchError(LaunchFailure.BAD_ACCOUNT, str(exc)) from exc
    return Launch(
        argv=(executable, *profile.login_command(remote=remote)),
        cwd=Path.home(),
        env=terminal_env(env),
    )


def terminal_env(base: Mapping[str, str]) -> dict[str, str]:
    """``base`` as the environment of a process on this server's terminal.

    It is told what the terminal is (an xterm-compatible one that shows colour and UTF-8), and it is not told what the
    server was started from: the emulator of the shell that started it, and the virtualenv the server runs in, whose
    ``python`` and ``pip`` the user must not find first.
    """
    env = dict(base)
    for name in _EMULATOR_IDENTITY_VARS:
        env.pop(name, None)
    env["TERM"] = DEFAULT_TERM
    env["COLORTERM"] = "truecolor"
    if os.name != "nt":
        _ensure_utf8_locale(env)
    _leave_server_venv(env)
    return env


def _ensure_utf8_locale(env: dict[str, str]) -> None:
    """Make the locale that takes effect a UTF-8 one, since the emulator speaks only UTF-8 and a shell in any other
    garbles non-ASCII text.

    A launch from a GUI has no locale at all. Of the variables set, the one that wins (``LC_ALL``, then ``LC_CTYPE``,
    then ``LANG``) is the one replaced, since changing another would leave the locale as it was.
    """
    for name in _LOCALE_VARS:
        if value := env.get(name):
            if not any(marker in value.upper() for marker in _UTF8_MARKERS):
                env[name] = _UTF8_LOCALE
            return
    env["LANG"] = _UTF8_LOCALE


def _leave_server_venv(env: dict[str, str]) -> None:
    """Take the virtualenv this server runs in out of ``env``; a server outside a virtualenv leaves it unchanged."""
    if sys.prefix == sys.base_prefix:
        return
    venv = _same(sys.prefix)
    if _same(env.get("VIRTUAL_ENV", "")) == venv:
        for name in _SERVER_VENV_VARS:
            env.pop(name, None)
    venv_bin = _same(os.path.join(sys.prefix, "Scripts" if os.name == "nt" else "bin"))
    path_name = next((name for name in env if name.upper() == "PATH"), None)
    if path_name is not None:
        entries = env[path_name].split(os.pathsep)
        env[path_name] = os.pathsep.join(entry for entry in entries if _same(entry) != venv_bin)


def _same(path: str) -> str:
    """``path`` in the form two spellings of one location share; empty stays empty."""
    return os.path.normcase(os.path.realpath(path)) if path else ""


def _shell_argv() -> tuple[str, ...]:
    """The shell of this machine's user, started as a login shell on POSIX so that its profile builds the user's ``PATH``."""
    if os.name == "nt":
        for name in ("pwsh", "powershell"):
            if found := shutil.which(name):
                return (found, "-NoLogo")
        return (os.environ.get("COMSPEC") or "cmd.exe",)
    candidates = (os.environ.get("SHELL"), "/bin/zsh" if sys.platform == "darwin" else None, "/bin/bash", "/bin/sh")
    for candidate in candidates:
        if (
            candidate
            and os.path.isabs(candidate)
            and Path(candidate).name not in _REFUSING_SHELLS
            and os.access(candidate, os.X_OK)
        ):
            return (candidate, "-l")
    raise TerminalLaunchError(LaunchFailure.UNUSABLE, "No shell was found on this machine")
