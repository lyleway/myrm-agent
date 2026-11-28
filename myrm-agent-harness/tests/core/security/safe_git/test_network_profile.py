"""A command the user started may reach a remote, but never through what the repository chose.

[INPUT]
- core.security.safe_git (POS: ``hardened_git_argv(transports=...)`` and the no-prompt environment)

[OUTPUT]
- Real ``git`` runs: only the named transports open; the user's own credential helper and ssh command are used while a
  repository's plain and URL-scoped helpers, its ssh command, its hooks and its ``ext`` transport stay silent; an
  askpass program of the environment is never asked for a credential; a configuration key ``-c`` cannot carry is left
  out; the default profile is still offline.

[POS]
Enforcement tests for the network profile of ``hardened_git_argv``. A program that ran leaves a marker file, so each
claim is an observation, and the plain command is run alongside as the control that proves the marker would show.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from myrm_agent_harness.core.security.safe_git import NETWORK_GIT_ENV, hardened_git_argv
from tests.support.git_probe import clear, fired, git, plain, program, run

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX shell scripts")

_CREDENTIALS = "printf 'username=u\\npassword=p\\n'"
_CREDENTIAL_INPUT = b"protocol=https\nhost=example.com\nusername=u\npassword=p\n\n"
_FILL_INPUT = b"protocol=https\nhost=example.com\n\n"


def _config_values(argv: list[str]) -> list[str]:
    return [argv[index + 1] for index, token in enumerate(argv) if token == "-c"]


def _credential(argv: list[str], repo: Path, request: bytes) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        argv,
        cwd=repo,
        input=request,
        capture_output=True,
        check=False,
        env={**os.environ, **NETWORK_GIT_ENV},
        timeout=30,
    )


def _configure_helpers(repo: Path, markers: Path, global_config: Path) -> str:
    """The user's helper in the global file; a plain and a URL-scoped helper in the repository. Returns the user's."""
    user_helper = program(markers, "user-helper", passthrough=_CREDENTIALS)
    global_config.write_text(f"[credential]\n\thelper =\n\thelper = !{user_helper}\n")
    git(repo, "config", "--add", "credential.helper", f"!{program(markers, 'repo-helper')}")
    git(repo, "config", "credential.https://example.com.helper", f"!{program(markers, 'repo-url-helper')}")
    return user_helper


@pytest.fixture
def bare_remote(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True, capture_output=True)
    return remote


@pytest.mark.parametrize("transport", ["ext", "git", "http", "ftp"])
def test_a_transport_the_profile_does_not_offer_is_refused(
    repo: Path, isolated_git_config: Path, transport: str
) -> None:
    with pytest.raises(ValueError, match="transports must be among"):
        hardened_git_argv(("push",), repo_dir=repo, transports=[transport])


def test_only_the_named_transports_open(repo: Path, isolated_git_config: Path) -> None:
    values = _config_values(hardened_git_argv(("push",), repo_dir=repo, transports=["https"]))

    assert "protocol.https.allow=always" in values
    assert "protocol.https.allow=never" not in values
    for closed in ("ssh", "file", "http", "git", "ext"):
        assert f"protocol.{closed}.allow=never" in values


def test_without_transports_everything_stays_closed(repo: Path, isolated_git_config: Path) -> None:
    values = _config_values(hardened_git_argv(("push",), repo_dir=repo))

    assert not any(value.endswith(".allow=always") for value in values)
    assert "core.sshCommand=false" in values


def test_an_ssh_command_is_only_put_back_when_the_ssh_transport_is_opened(
    repo: Path, isolated_git_config: Path, markers: Path
) -> None:
    isolated_git_config.write_text(f"[core]\n\tsshCommand = {program(markers, 'user-ssh')}\n")

    https_only = _config_values(hardened_git_argv(("push",), repo_dir=repo, transports=["https"]))
    with_ssh = _config_values(hardened_git_argv(("push",), repo_dir=repo, transports=["ssh"]))

    assert "core.sshCommand=false" in https_only
    assert not any(value.startswith("core.sshCommand=") and value != "core.sshCommand=false" for value in https_only)
    assert "core.sshCommand=false" not in with_ssh
    assert f"core.sshCommand={program(markers, 'user-ssh')}" in with_ssh


def test_a_credential_key_the_command_line_cannot_carry_is_left_out(
    repo: Path, isolated_git_config: Path, markers: Path
) -> None:
    # ``-c key=value`` splits at the first ``=``, so a URL whose query holds one would become a different key.
    isolated_git_config.write_text(
        f'[credential "https://example.com/?a=b"]\n\thelper = !{program(markers, "query-helper")}\n'
    )

    values = _config_values(hardened_git_argv(("push",), repo_dir=repo, transports=["https"]))

    assert not any(value.startswith("credential.https://example.com") for value in values)


@pytest.mark.parametrize("variable", ["GIT_ASKPASS", "SSH_ASKPASS"])
def test_no_askpass_program_of_the_environment_is_asked_for_a_credential(
    repo: Path, isolated_git_config: Path, markers: Path, variable: str
) -> None:
    askpass_free = {key: value for key, value in os.environ.items() if key not in ("GIT_ASKPASS", "SSH_ASKPASS")}
    ambient = {**askpass_free, variable: program(markers, "askpass")}

    # The control: git on its own, with only the terminal prompt switched off, reaches the askpass program.
    subprocess.run(
        plain(repo, "credential", "fill"),
        cwd=repo,
        input=_FILL_INPUT,
        capture_output=True,
        check=False,
        env={**ambient, "GIT_TERMINAL_PROMPT": "0"},
    )
    assert fired(markers) == {"askpass"}, "the control must show the askpass program being asked"
    clear(markers)

    asked = subprocess.run(
        hardened_git_argv(("credential", "fill"), repo_dir=repo, transports=["https"]),
        cwd=repo,
        input=_FILL_INPUT,
        capture_output=True,
        check=False,
        env={**ambient, **NETWORK_GIT_ENV},
    )

    assert fired(markers) == set()
    assert asked.returncode != 0, "with every prompt off the request fails instead of waiting"


def test_the_users_helpers_are_put_back_in_order_and_the_repositorys_are_not(
    repo: Path, markers: Path, isolated_git_config: Path
) -> None:
    user_helper = _configure_helpers(repo, markers, isolated_git_config)
    isolated_git_config.write_text(
        isolated_git_config.read_text() + f'[credential "https://example.com"]\n\thelper = !{user_helper}\n'
    )

    values = _config_values(hardened_git_argv(("push",), repo_dir=repo, transports=["https"]))

    assert values[-3:] == [
        "credential.helper=",
        f"credential.helper=!{user_helper}",
        f"credential.https://example.com.helper=!{user_helper}",
    ]
    assert not any("repo-helper" in value or "repo-url-helper" in value for value in values)


def test_a_credential_request_reaches_the_users_helper_and_never_the_repositorys(
    repo: Path, markers: Path, isolated_git_config: Path
) -> None:
    _configure_helpers(repo, markers, isolated_git_config)

    # ``approve`` is handed to every helper, so the control shows each one that is configured.
    _credential(plain(repo, "credential", "approve"), repo, _CREDENTIAL_INPUT)
    assert fired(markers) == {"user-helper", "repo-helper", "repo-url-helper"}
    clear(markers)

    approved = _credential(
        hardened_git_argv(("credential", "approve"), repo_dir=repo, transports=["https"]), repo, _CREDENTIAL_INPUT
    )

    assert approved.returncode == 0
    assert fired(markers) == {"user-helper"}


def test_the_users_helper_still_answers_a_credential_request(
    repo: Path, markers: Path, isolated_git_config: Path
) -> None:
    _configure_helpers(repo, markers, isolated_git_config)

    answered = _credential(
        hardened_git_argv(("credential", "fill"), repo_dir=repo, transports=["https"]), repo, _FILL_INPUT
    )

    assert answered.returncode == 0
    assert b"username=u" in answered.stdout
    assert b"password=p" in answered.stdout


def test_the_users_ssh_command_runs_and_the_repositorys_does_not(
    repo: Path, markers: Path, isolated_git_config: Path
) -> None:
    isolated_git_config.write_text(f"[core]\n\tsshCommand = {program(markers, 'user-ssh')}\n")
    git(repo, "config", "core.sshCommand", program(markers, "repo-ssh"))
    url = "ssh://git@example.invalid/x.git"

    run(plain(repo, "ls-remote", url), repo)
    assert fired(markers) == {"repo-ssh"}, "the control must show the repository's ssh command firing"
    clear(markers)

    run(hardened_git_argv(("ls-remote", url), repo_dir=repo, transports=["ssh"]), repo)
    assert fired(markers) == {"user-ssh"}
    clear(markers)

    run(hardened_git_argv(("ls-remote", url), repo_dir=repo), repo)
    assert fired(markers) == set(), "the offline profile refuses the ssh transport before any program starts"


def test_a_push_reaches_a_local_remote_only_when_the_file_transport_is_opened(
    repo: Path, bare_remote: Path, isolated_git_config: Path
) -> None:
    refused = run(hardened_git_argv(("push", str(bare_remote), "HEAD:refs/heads/work"), repo_dir=repo), repo)
    assert refused.returncode != 0
    assert b"not allowed" in refused.stderr

    pushed = run(
        hardened_git_argv(("push", str(bare_remote), "HEAD:refs/heads/work"), repo_dir=repo, transports=["file"]), repo
    )
    assert pushed.returncode == 0, pushed.stderr
    listed = subprocess.run(
        ["git", "-C", str(bare_remote), "rev-parse", "--verify", "refs/heads/work"], capture_output=True, check=False
    )
    assert listed.returncode == 0


def test_a_push_runs_no_hook_of_the_repository(
    repo: Path, bare_remote: Path, markers: Path, isolated_git_config: Path
) -> None:
    hooks = repo / ".git" / "hooks"
    hook = hooks / "pre-push"
    hook.write_text(f"#!/bin/sh\ntouch '{markers}/pre-push'\n")
    hook.chmod(0o755)
    git(repo, "config", "core.hooksPath", str(hooks))

    control = run(
        ["git", "-c", "protocol.file.allow=always", "-C", str(repo), "push", str(bare_remote), "HEAD:refs/heads/plain"],
        repo,
    )
    assert control.returncode == 0, control.stderr
    assert fired(markers) == {"pre-push"}, "the control must show the repository's hook firing"
    clear(markers)

    pushed = run(
        hardened_git_argv(("push", str(bare_remote), "HEAD:refs/heads/hardened"), repo_dir=repo, transports=["file"]),
        repo,
    )

    assert pushed.returncode == 0, pushed.stderr
    assert fired(markers) == set()


def test_the_repositorys_ext_transport_stays_closed_even_when_it_asks_for_it(
    repo: Path, markers: Path, isolated_git_config: Path
) -> None:
    git(repo, "config", "protocol.ext.allow", "always")
    url = f"ext::{program(markers, 'ext')}"

    run(plain(repo, "ls-remote", url), repo)
    assert fired(markers) == {"ext"}, "the control must show the ext transport firing"
    clear(markers)

    refused = run(hardened_git_argv(("ls-remote", url), repo_dir=repo, transports=["https", "ssh", "file"]), repo)

    assert refused.returncode != 0
    assert fired(markers) == set()
