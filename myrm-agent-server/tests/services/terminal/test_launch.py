"""What a terminal runs: the user's shell with a clean environment, or the login of an installed CLI in its own home."""

from __future__ import annotations

import dataclasses
import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from myrm_agent_harness.api.terminal import DEFAULT_TERM
from myrm_agent_harness.toolkits.acp.auth import AccountStore
from myrm_agent_harness.toolkits.acp.drivers import all_drivers, driver_for

from app.platform_utils.deployment_capabilities import get_deployment_capabilities
from app.services.terminal import launch as launch_module
from app.services.terminal.errors import LaunchFailure, TerminalLaunchError
from app.services.terminal.launch import login_launch, shell_launch, terminal_env
from tests.support.chat_workspace import chats_bound_to_workspaces

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the shell, locale and virtualenv rules are POSIX rules")

# Names that must never reach a terminal, whatever their value looks like.
_SECRETS = {
    "OPENAI_API_KEY": "placeholder",
    "MYRM_VAULT_MASTER_KEY": "placeholder",
    "DATABASE_URL": "placeholder",
    "GITHUB_TOKEN": "placeholder",
}
# Names the server runs on that a shell the user types into must not inherit.
_SERVER_INTERNALS = {"PYTHONPATH": "/somewhere", "NODE_ENV": "production", "UV_PROJECT_ENVIRONMENT": ".venv"}


@pytest.fixture
def server_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The environment of a server that holds secrets, internals and an ssh agent; returns the user's home."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    for name, value in {**_SECRETS, **_SERVER_INTERNALS, "SSH_AUTH_SOCK": "/tmp/agent.sock"}.items():
        monkeypatch.setenv(name, value)
    return home


@pytest.fixture
def user_shell(monkeypatch: pytest.MonkeyPatch) -> str:
    shell = "/bin/sh"
    monkeypatch.setenv("SHELL", shell)
    return shell


# --- the environment -------------------------------------------------------------------------------------------------


def test_the_terminal_is_told_what_it_is_and_not_what_the_server_was_started_from() -> None:
    env = terminal_env(
        {"TERM": "dumb", "COLORTERM": "", "TERM_PROGRAM": "iTerm.app", "TERM_PROGRAM_VERSION": "3.5", "PATH": "/usr/bin"}
    )

    assert env["TERM"] == DEFAULT_TERM
    assert env["COLORTERM"] == "truecolor"
    assert "TERM_PROGRAM" not in env
    assert "TERM_PROGRAM_VERSION" not in env
    assert env["PATH"] == "/usr/bin"


def test_the_environment_given_is_not_changed() -> None:
    given = {"TERM": "dumb"}

    terminal_env(given)

    assert given == {"TERM": "dumb"}


@posix_only
@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ({}, {"LANG": launch_module._UTF8_LOCALE}),
        ({"LANG": "C"}, {"LANG": launch_module._UTF8_LOCALE}),
        ({"LANG": "POSIX"}, {"LANG": launch_module._UTF8_LOCALE}),
        ({"LANG": "en_US.UTF-8"}, {"LANG": "en_US.UTF-8"}),
        ({"LANG": "de_DE.utf8"}, {"LANG": "de_DE.utf8"}),
        # The variable that wins is the one replaced; another would leave the locale as it was.
        ({"LC_ALL": "C", "LANG": "en_US.UTF-8"}, {"LC_ALL": launch_module._UTF8_LOCALE, "LANG": "en_US.UTF-8"}),
        ({"LC_CTYPE": "C", "LANG": "en_US.UTF-8"}, {"LC_CTYPE": launch_module._UTF8_LOCALE, "LANG": "en_US.UTF-8"}),
        ({"LC_ALL": "zh_CN.UTF-8", "LANG": "C"}, {"LC_ALL": "zh_CN.UTF-8", "LANG": "C"}),
    ],
)
def test_the_locale_that_takes_effect_is_a_utf8_one(given: dict[str, str], expected: dict[str, str]) -> None:
    env = terminal_env(given)

    assert {name: env[name] for name in expected} == expected
    assert {name for name in env if name.startswith("LC_") or name == "LANG"} == set(expected)


def _venv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    venv = tmp_path / "server-venv"
    (venv / ("Scripts" if os.name == "nt" else "bin")).mkdir(parents=True)
    monkeypatch.setattr(sys, "prefix", str(venv))
    monkeypatch.setattr(sys, "base_prefix", "/usr")
    return venv


def test_the_virtualenv_the_server_runs_in_is_not_the_terminals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    venv = _venv(tmp_path, monkeypatch)
    bin_dir = venv / ("Scripts" if os.name == "nt" else "bin")

    env = terminal_env(
        {
            "PATH": os.pathsep.join([str(bin_dir), "/usr/bin", str(bin_dir) + os.sep, "/bin"]),
            "VIRTUAL_ENV": str(venv),
            "VIRTUAL_ENV_PROMPT": "(server-venv)",
        }
    )

    assert env["PATH"] == os.pathsep.join(["/usr/bin", "/bin"])
    assert "VIRTUAL_ENV" not in env
    assert "VIRTUAL_ENV_PROMPT" not in env


def test_another_virtualenv_is_left_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _venv(tmp_path, monkeypatch)
    other = tmp_path / "other-venv"
    (other / "bin").mkdir(parents=True)

    env = terminal_env({"PATH": f"{other / 'bin'}{os.pathsep}/usr/bin", "VIRTUAL_ENV": str(other)})

    assert env["PATH"] == f"{other / 'bin'}{os.pathsep}/usr/bin"
    assert env["VIRTUAL_ENV"] == str(other)


def test_a_server_outside_a_virtualenv_leaves_the_directory_of_its_interpreter_on_the_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Outside a virtualenv that directory is the system's (``/usr/bin``), which a shell cannot do without."""
    monkeypatch.setattr(sys, "base_prefix", sys.prefix)
    interpreter_dir = os.path.join(sys.prefix, "Scripts" if os.name == "nt" else "bin")
    path = os.pathsep.join([interpreter_dir, "/usr/bin"])

    env = terminal_env({"PATH": path, "VIRTUAL_ENV": sys.prefix})

    assert env["PATH"] == path
    assert env["VIRTUAL_ENV"] == sys.prefix


# --- the shell -------------------------------------------------------------------------------------------------------


@posix_only
async def test_a_shell_without_a_chat_starts_in_the_home_as_a_login_shell(server_env: Path, user_shell: str) -> None:
    launch = await shell_launch(None)

    assert launch.cwd == server_env
    assert launch.argv == (user_shell, "-l")


@posix_only
async def test_a_shell_inherits_neither_secrets_nor_what_the_server_runs_on(server_env: Path, user_shell: str) -> None:
    launch = await shell_launch(None)

    assert not (set(_SECRETS) | set(_SERVER_INTERNALS)) & set(launch.env)
    assert launch.env["HOME"] == str(server_env)
    assert launch.env["PATH"]
    assert launch.env["TERM"] == DEFAULT_TERM


@posix_only
async def test_a_shell_finds_the_ssh_agent_of_the_user(server_env: Path, user_shell: str) -> None:
    launch = await shell_launch(None)

    assert launch.env["SSH_AUTH_SOCK"] == "/tmp/agent.sock"


@posix_only
async def test_a_shell_starts_in_the_workspace_of_its_chat(server_env: Path, user_shell: str, tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    with chats_bound_to_workspaces({"chat-1": workspace}):
        launch = await shell_launch("chat-1")

    assert launch.cwd == workspace.resolve()


@pytest.mark.parametrize("chat_id", ["chat-without-workspace", "../escape", "a/b"])
async def test_a_chat_without_a_workspace_directory_has_no_shell(server_env: Path, tmp_path: Path, chat_id: str) -> None:
    with chats_bound_to_workspaces({"chat-without-workspace": tmp_path / "never-created"}):
        with pytest.raises(TerminalLaunchError) as raised:
            await shell_launch(chat_id)

    assert raised.value.reason is LaunchFailure.WORKSPACE_MISSING


@posix_only
@pytest.mark.parametrize("refusing", ["/usr/sbin/nologin", "/usr/bin/false", "zsh", ""])
async def test_a_shell_that_cannot_be_typed_into_is_replaced_by_one_that_can(
    server_env: Path, monkeypatch: pytest.MonkeyPatch, refusing: str
) -> None:
    monkeypatch.setenv("SHELL", refusing)

    launch = await shell_launch(None)

    assert Path(launch.argv[0]).name in {"zsh", "bash", "sh"}
    assert os.access(launch.argv[0], os.X_OK)
    assert launch.argv[1:] == ("-l",)


@posix_only
async def test_a_shell_that_is_named_and_not_located_is_never_started(
    server_env: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``SHELL=zsh`` would start whichever executable of that name sits in the directory the server runs from."""
    planted = tmp_path / "planted-shell"
    planted.write_text("#!/bin/sh\n")
    planted.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHELL", planted.name)

    launch = await shell_launch(None)

    assert os.path.isabs(launch.argv[0])
    assert launch.argv[0] != planted.name


@posix_only
async def test_a_machine_without_any_shell_says_so(server_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHELL", "/bin/sh")
    real_access = os.access
    shells = {"/bin/sh", "/bin/bash", "/bin/zsh"}
    monkeypatch.setattr(os, "access", lambda path, mode, **kw: str(path) not in shells and real_access(path, mode, **kw))

    with pytest.raises(TerminalLaunchError) as raised:
        await shell_launch(None)

    assert raised.value.reason is LaunchFailure.UNUSABLE


# --- the login of a CLI ----------------------------------------------------------------------------------------------


@dataclasses.dataclass
class _Machine:
    store: AccountStore
    executables: dict[str, str | None]
    home: Path


@pytest.fixture
def machine(server_env: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Machine]:
    """A local machine where every known CLI is installed, and a store for accounts."""
    store = AccountStore(tmp_path / "accounts")
    executables: dict[str, str | None] = {spec.backend: str(tmp_path / "bin" / spec.backend) for spec in all_drivers()}

    async def detected(backend: str) -> str | None:
        return executables[backend]

    monkeypatch.setattr(launch_module, "account_store", lambda: store)
    monkeypatch.setattr(launch_module, "detected_executable", detected)
    monkeypatch.setattr(
        launch_module,
        "get_deployment_capabilities",
        lambda: dataclasses.replace(get_deployment_capabilities(), allows_subscription_login=True),
    )
    monkeypatch.setattr(launch_module, "blocked_backend", lambda backend: None)
    for spec in all_drivers():
        for name in spec.relocation_vars:
            monkeypatch.delenv(name, raising=False)
    yield _Machine(store, executables, server_env)


BACKENDS = [spec.backend for spec in all_drivers()]


@pytest.mark.parametrize("backend", BACKENDS)
async def test_a_login_runs_the_installed_cli_with_its_own_login_command(machine: _Machine, backend: str) -> None:
    spec = driver_for(backend)
    assert spec is not None

    launch = await login_launch(backend, None, remote=False)

    assert launch.argv == (machine.executables[backend], *spec.login_args)
    assert launch.cwd == machine.home
    assert launch.env["TERM"] == DEFAULT_TERM


@pytest.mark.parametrize("backend", BACKENDS)
async def test_a_login_in_an_account_keeps_every_variable_that_moves_the_cli_into_that_home(
    machine: _Machine, backend: str
) -> None:
    spec = driver_for(backend)
    assert spec is not None

    launch = await login_launch(backend, "work", remote=False)

    home = machine.store.get(backend, "work").home
    assert home.is_dir()
    assert spec.isolated_env(home).items() <= launch.env.items()


@pytest.mark.parametrize("backend", BACKENDS)
async def test_a_login_has_no_secret_and_no_ssh_agent(machine: _Machine, backend: str) -> None:
    launch = await login_launch(backend, "work", remote=False)

    assert not (set(_SECRETS) | set(_SERVER_INTERNALS) | {"SSH_AUTH_SOCK"}) & set(launch.env)
    assert launch.env["PATH"]


@pytest.mark.parametrize("backend", BACKENDS)
async def test_a_browser_on_another_machine_gets_the_login_that_works_from_there(machine: _Machine, backend: str) -> None:
    spec = driver_for(backend)
    assert spec is not None

    launch = await login_launch(backend, None, remote=True)

    assert launch.argv[1:] == spec.login_command(remote=True)


async def test_without_an_account_the_cli_logs_in_to_its_own_home(machine: _Machine) -> None:
    spec = driver_for("claude")
    assert spec is not None

    launch = await login_launch("claude", None, remote=False)

    assert not set(spec.relocation_vars) & set(launch.env)
    assert machine.store.list() == []


@pytest.mark.parametrize("name", ["Bad Name", "../up", "x" * 40, ""])
async def test_an_account_name_that_cannot_name_an_account_is_refused_and_nothing_is_made(machine: _Machine, name: str) -> None:
    with pytest.raises(TerminalLaunchError) as raised:
        await login_launch("claude", name, remote=False)

    assert raised.value.reason is LaunchFailure.BAD_ACCOUNT
    assert machine.store.list() == []


async def test_an_agent_nobody_knows_has_no_login(machine: _Machine) -> None:
    with pytest.raises(TerminalLaunchError) as raised:
        await login_launch("not-an-agent", None, remote=False)

    assert raised.value.reason is LaunchFailure.UNKNOWN_BACKEND


async def test_an_agent_that_is_not_installed_has_no_login(machine: _Machine) -> None:
    machine.executables["claude"] = None

    with pytest.raises(TerminalLaunchError) as raised:
        await login_launch("claude", "work", remote=False)

    assert raised.value.reason is LaunchFailure.NOT_INSTALLED
    assert machine.store.list() == []


async def test_a_deployment_without_subscription_login_has_no_login(machine: _Machine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        launch_module,
        "get_deployment_capabilities",
        lambda: dataclasses.replace(get_deployment_capabilities(), allows_subscription_login=False),
    )

    with pytest.raises(TerminalLaunchError) as raised:
        await login_launch("claude", "work", remote=False)

    assert raised.value.reason is LaunchFailure.NOT_ALLOWED
    assert machine.store.list() == []


async def test_an_agent_the_deployment_does_not_run_has_no_login(machine: _Machine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(launch_module, "blocked_backend", lambda backend: backend)

    with pytest.raises(TerminalLaunchError) as raised:
        await login_launch("codex", None, remote=False)

    assert raised.value.reason is LaunchFailure.NOT_ALLOWED
