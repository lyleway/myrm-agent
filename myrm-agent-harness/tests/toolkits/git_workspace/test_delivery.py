"""Delivery: the target a person confirms, a push that never forces, a pull request only where the machine can open one.

[INPUT]
- toolkits.git_workspace (POS: resolve_push_target / push_branch / create_pull_request)

[OUTPUT]
- Real ``git`` against a local bare remote and fake ssh and ``gh`` programs: a push reaches the remote and sets the
  upstream; a moved remote, a rejected push, a failed login, an unreachable host, a timeout and an unsupported remote are
  each their own reason; a pull request carries its arguments safely, degrades to a link without ``gh``, and ``gh`` runs
  ``git`` under the hardened configuration of the repository it was started in.

[POS]
Behaviour tests for ``delivery``. No test reaches the internet: the remote is a directory, ssh and ``gh`` are scripts.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.git_workspace import (
    DeliveryError,
    DeliveryFailure,
    ProcessResult,
    create_pull_request,
    push_branch,
    resolve_push_target,
)
from myrm_agent_harness.toolkits.git_workspace import delivery as delivery_module
from tests.support.git_probe import clear, fired, git, program

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX shell scripts")

# What a command that must never wait for a person is started with: no terminal, credential-manager, askpass or ssh prompt.
_NO_PROMPT = ("GIT_TERMINAL_PROMPT=0", "GCM_INTERACTIVE=never", "GIT_ASKPASS=", "SSH_ASKPASS_REQUIRE=never")


def _out(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


def _attach(repo: Path, remote: Path | str, name: str = "origin") -> None:
    git(repo, "remote", "add", name, str(remote))


async def _failure(coroutine: object) -> DeliveryError:
    with pytest.raises(DeliveryError) as raised:
        await coroutine  # type: ignore[misc]
    return raised.value


async def test_the_target_is_the_remote_and_its_url(repo: Path, bare_remote: Path) -> None:
    _attach(repo, bare_remote)

    target = await resolve_push_target(str(repo))

    assert (target.remote, target.url, target.web_url) == ("origin", str(bare_remote), None)


async def test_a_push_url_that_differs_from_the_fetch_url_is_the_one_shown(repo: Path, bare_remote: Path) -> None:
    _attach(repo, "/srv/fetch-only.git")
    git(repo, "remote", "set-url", "--push", "origin", str(bare_remote))

    assert (await resolve_push_target(str(repo))).url == str(bare_remote)


async def test_credentials_in_the_url_are_not_part_of_the_target(repo: Path) -> None:
    _attach(repo, "https://user:s3cret@git.example.invalid/o/r.git")

    target = await resolve_push_target(str(repo))

    assert target.url == "https://git.example.invalid/o/r.git"
    assert target.web_url == "https://git.example.invalid/o/r"


async def test_no_remote_is_its_own_reason(repo: Path) -> None:
    error = await _failure(resolve_push_target(str(repo)))

    assert error.reason is DeliveryFailure.NO_REMOTE


@pytest.mark.parametrize("remote", ["-x", "a b", "--upload-pack=x", "", "a/../b", ".hidden"])
async def test_a_remote_name_git_could_read_as_an_option_is_refused_before_git_starts(
    repo: Path, remote: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def never(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("git must not be started for a remote name that is not one")

    monkeypatch.setattr(delivery_module, "run_git", never)

    error = await _failure(resolve_push_target(str(repo), remote))

    assert error.reason is DeliveryFailure.NO_REMOTE
    assert error.message == "Invalid remote name"


@pytest.mark.parametrize("branch", ["-oops", "--upload-pack=evil"])
async def test_a_checked_out_branch_name_git_could_read_as_an_option_is_never_pushed(
    repo: Path, bare_remote: Path, branch: str
) -> None:
    _attach(repo, bare_remote)
    (repo / ".git" / "HEAD").write_text(f"ref: refs/heads/{branch}\n")  # git itself refuses to create such a branch

    error = await _failure(push_branch(str(repo)))

    assert error.reason is DeliveryFailure.INVALID_BRANCH
    assert _out(bare_remote, "for-each-ref") == ""


async def test_a_url_with_credentials_in_what_git_printed_is_redacted_before_the_caller_sees_it(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _attach(repo, "https://user:s3cret@git.example.invalid/o/r.git")

    async def failed_push(*_args: object, **_kwargs: object) -> ProcessResult:
        stderr = "fatal: unable to access 'https://user:s3cret@git.example.invalid/o/r.git/': Could not resolve host"
        return ProcessResult([], 128, "", stderr)

    monkeypatch.setattr(delivery_module, "run_git_network", failed_push)

    error = await _failure(push_branch(str(repo)))

    assert error.reason is DeliveryFailure.NETWORK
    assert error.message == "fatal: unable to access 'https://git.example.invalid/o/r.git/': Could not resolve host"


def _every_step(repo: Path) -> list[object]:
    return [
        resolve_push_target(str(repo)),
        push_branch(str(repo)),
        create_pull_request(str(repo), base="main", title="t"),
    ]


async def test_a_repository_git_cannot_be_run_in_safely_is_a_reason_at_every_step(
    repo: Path, bare_remote: Path
) -> None:
    _attach(repo, bare_remote)
    # A repository-local conditional include is the one config shape the helper cannot neutralise key by key.
    git(repo, "config", "includeIf.onbranch:main.path", "/nonexistent/included.config")

    for step in _every_step(repo):
        assert (await _failure(step)).reason is DeliveryFailure.UNSAFE_REPOSITORY


async def test_a_command_that_runs_out_of_time_is_a_reason_at_every_step(
    repo: Path, bare_remote: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _attach(repo, bare_remote)

    async def out_of_time(*_args: object, **_kwargs: object) -> None:
        raise TimeoutError

    monkeypatch.setattr(delivery_module, "run_git", out_of_time)

    for step in _every_step(repo):
        assert (await _failure(step)).reason is DeliveryFailure.TIMEOUT


@posix_only
@pytest.mark.parametrize(
    "url",
    [
        "http://git.example.invalid/o/r.git",
        "git://git.example.invalid/o/r.git",
        "ext::sh -c true",
        "ssh://-oProxyCommand=evil/x",
        "git@-oProxyCommand=evil:x",
    ],
)
async def test_a_remote_the_toolkit_does_not_push_to_is_refused_before_any_process_starts(
    repo: Path, markers: Path, url: str
) -> None:
    _attach(repo, url)
    git(repo, "config", "protocol.ext.allow", "always")

    error = await _failure(push_branch(str(repo)))

    assert error.reason is DeliveryFailure.UNSUPPORTED_REMOTE
    assert fired(markers) == set()


async def test_a_push_reaches_the_remote_and_makes_it_the_upstream(repo: Path, bare_remote: Path) -> None:
    _attach(repo, bare_remote)
    head = _out(repo, "rev-parse", "HEAD")

    target = await push_branch(str(repo))

    assert target.url == str(bare_remote)
    assert _out(bare_remote, "rev-parse", "refs/heads/main") == head
    assert _out(repo, "rev-parse", "--abbrev-ref", "main@{upstream}") == "origin/main"


async def test_a_second_push_carries_only_the_new_commit(repo: Path, bare_remote: Path) -> None:
    _attach(repo, bare_remote)
    await push_branch(str(repo))
    (repo / "more.txt").write_text("more")
    git(repo, "add", "more.txt")
    git(repo, "commit", "-q", "-m", "more")

    await push_branch(str(repo))

    assert _out(bare_remote, "rev-parse", "refs/heads/main") == _out(repo, "rev-parse", "HEAD")


async def test_a_remote_that_moved_since_it_was_shown_is_not_pushed_to(
    repo: Path, bare_remote: Path, tmp_path: Path
) -> None:
    _attach(repo, bare_remote)
    shown = await resolve_push_target(str(repo))
    elsewhere = tmp_path / "elsewhere.git"
    subprocess.run(["git", "init", "-q", "--bare", str(elsewhere)], check=True, capture_output=True)
    git(repo, "remote", "set-url", "origin", str(elsewhere))

    error = await _failure(push_branch(str(repo), expected_url=shown.url))

    assert error.reason is DeliveryFailure.REMOTE_CHANGED
    nothing_arrived = subprocess.run(
        ["git", "-C", str(elsewhere), "rev-parse", "--verify", "-q", "refs/heads/main"],
        capture_output=True,
        check=False,
    )
    assert nothing_arrived.returncode != 0


async def test_a_push_the_remote_would_lose_history_for_is_rejected_and_never_forced(
    repo: Path, bare_remote: Path, tmp_path: Path
) -> None:
    _attach(repo, bare_remote)
    await push_branch(str(repo))
    other = tmp_path / "other"
    subprocess.run(
        ["git", "-c", "protocol.file.allow=always", "clone", "-q", str(bare_remote), str(other)],
        check=True,
        capture_output=True,
    )
    git(other, "config", "user.email", "o@example.com")
    git(other, "config", "user.name", "o")
    (other / "theirs.txt").write_text("theirs")
    git(other, "add", "theirs.txt")
    git(other, "commit", "-q", "-m", "theirs")
    git(other, "-c", "protocol.file.allow=always", "push", "-q", "origin", "main")
    theirs = _out(bare_remote, "rev-parse", "refs/heads/main")
    (repo / "mine.txt").write_text("mine")
    git(repo, "add", "mine.txt")
    git(repo, "commit", "-q", "-m", "mine")

    error = await _failure(push_branch(str(repo)))

    assert error.reason is DeliveryFailure.REJECTED
    assert _out(bare_remote, "rev-parse", "refs/heads/main") == theirs


async def test_a_detached_head_is_not_pushed(repo: Path, bare_remote: Path) -> None:
    _attach(repo, bare_remote)
    git(repo, "checkout", "-q", "--detach", "HEAD")

    assert (await _failure(push_branch(str(repo)))).reason is DeliveryFailure.DETACHED_HEAD


async def test_an_unreachable_host_is_a_network_failure_without_the_credentials_in_it(repo: Path) -> None:
    _attach(repo, "https://user:s3cret@127.0.0.1:1/o/r.git")

    error = await _failure(push_branch(str(repo), timeout=30))

    assert error.reason is DeliveryFailure.NETWORK
    assert "s3cret" not in error.message


@posix_only
async def test_a_refused_login_is_an_authentication_failure(repo: Path, global_config: Path, tmp_path: Path) -> None:
    refuse = tmp_path / "refuse-ssh.sh"
    refuse.write_text("#!/bin/sh\necho 'git@host.invalid: Permission denied (publickey).' >&2\nexit 255\n")
    refuse.chmod(0o755)
    global_config.write_text(f"[core]\n\tsshCommand = {refuse}\n")
    _attach(repo, "git@host.invalid:o/r.git")

    error = await _failure(push_branch(str(repo)))

    assert error.reason is DeliveryFailure.AUTH_REQUIRED


@posix_only
async def test_the_repositorys_own_ssh_command_is_not_used_for_a_push(
    repo: Path, global_config: Path, tmp_path: Path, markers: Path
) -> None:
    git(repo, "config", "core.sshCommand", program(markers, "repo-ssh"))
    _attach(repo, "git@host.invalid:o/r.git")

    await _failure(push_branch(str(repo)))

    assert "repo-ssh" not in fired(markers)


@posix_only
async def test_a_push_runs_with_every_prompt_switched_off(repo: Path, global_config: Path, tmp_path: Path) -> None:
    seen = tmp_path / "ssh.env"
    spy = tmp_path / "spy-ssh.sh"
    spy.write_text(f"#!/bin/sh\nenv > '{seen}'\nexit 255\n")
    spy.chmod(0o755)
    global_config.write_text(f"[core]\n\tsshCommand = {spy}\n")
    _attach(repo, "git@host.invalid:o/r.git")

    await _failure(push_branch(str(repo)))

    environment = seen.read_text().splitlines()
    for line in _NO_PROMPT:
        assert line in environment


@posix_only
async def test_a_push_that_never_finishes_ends_at_its_timeout_with_the_whole_group(
    repo: Path, global_config: Path, tmp_path: Path
) -> None:
    pidfile = tmp_path / "ssh.pid"
    hang = tmp_path / "hang-ssh.sh"
    hang.write_text(f"#!/bin/sh\necho $$ > '{pidfile}'\nsleep 60\n")
    hang.chmod(0o755)
    global_config.write_text(f"[core]\n\tsshCommand = {hang}\n")
    _attach(repo, "git@host.invalid:o/r.git")
    started = time.monotonic()

    error = await _failure(push_branch(str(repo), timeout=2))

    assert error.reason is DeliveryFailure.TIMEOUT
    assert time.monotonic() - started < 15
    pid = int(pidfile.read_text())
    for _ in range(60):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


@pytest.fixture
def fake_gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """A ``gh`` on PATH that records how it was called, what it ran in, and answers as ``FAKE_GH_MODE`` says."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    arguments, environment = tmp_path / "gh.args", tmp_path / "gh.env"
    script = bin_dir / "gh"
    script.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$@" > "{arguments}"\n'
        f'env > "{environment}"\n'
        'case "$FAKE_GH_MODE" in\n'
        '  ok) echo "https://github.com/o/r/pull/7" ;;\n'
        '  exists) echo "a pull request for branch already exists:" >&2; echo "https://github.com/o/r/pull/3" >&2; exit 1 ;;\n'
        '  unauthenticated) echo "To get started with GitHub CLI, please run:  gh auth login" >&2; exit 4 ;;\n'
        '  git-status) git status --porcelain >/dev/null 2>&1; echo "https://github.com/o/r/pull/9" ;;\n'
        '  boom) echo "unexpected failure" >&2; exit 2 ;;\n'
        '  leaky) echo "fatal: could not read https://user:s3cret@github.com/o/r.git" >&2; exit 2 ;;\n'
        "esac\n"
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_MODE", "ok")
    return {"args": arguments, "env": environment}


@posix_only
async def test_a_pull_request_is_opened_with_every_argument_attached_to_its_flag(
    repo: Path, fake_gh: dict[str, Path]
) -> None:
    _attach(repo, "git@github.com:o/r.git")

    result = await create_pull_request(str(repo), base="main", title="--title=sneaky", body="--web\nsecond line")

    assert result.url == "https://github.com/o/r/pull/7"
    assert result.reason is None
    assert result.compare_url == "https://github.com/o/r/compare/main...main?expand=1"
    recorded = fake_gh["args"].read_text().splitlines()
    assert recorded[:3] == ["pr", "create", "--repo=github.com/o/r"]
    assert "--head=main" in recorded
    assert "--base=main" in recorded
    assert "--title=--title=sneaky" in recorded
    assert "--body=--web" in recorded
    assert "--web" not in recorded, "a body line must never become a flag"


@posix_only
async def test_an_existing_pull_request_is_reported_with_its_url(
    repo: Path, fake_gh: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_GH_MODE", "exists")
    _attach(repo, "https://github.com/o/r.git")

    result = await create_pull_request(str(repo), base="main", title="t")

    assert result.url == "https://github.com/o/r/pull/3"
    assert result.reason is DeliveryFailure.PR_EXISTS


@posix_only
async def test_a_gh_that_is_not_signed_in_degrades_to_the_link(
    repo: Path, fake_gh: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_GH_MODE", "unauthenticated")
    _attach(repo, "https://github.com/o/r.git")

    result = await create_pull_request(str(repo), base="main", title="t")

    assert result.url is None
    assert result.reason is DeliveryFailure.GH_UNAUTHENTICATED
    assert result.compare_url == "https://github.com/o/r/compare/main...main?expand=1"


@posix_only
async def test_any_other_gh_failure_is_an_error_with_the_link(
    repo: Path, fake_gh: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_GH_MODE", "boom")
    _attach(repo, "https://github.com/o/r.git")

    result = await create_pull_request(str(repo), base="main", title="t")

    assert (result.url, result.reason) == (None, DeliveryFailure.ERROR)
    assert result.compare_url is not None


@posix_only
async def test_a_url_with_credentials_in_what_gh_printed_never_reaches_the_log(
    repo: Path, fake_gh: dict[str, Path], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("FAKE_GH_MODE", "leaky")
    _attach(repo, "https://github.com/o/r.git")

    with caplog.at_level(logging.WARNING, logger=delivery_module.logger.name):
        await create_pull_request(str(repo), base="main", title="t")

    assert "gh pr create failed" in caplog.text
    assert "s3cret" not in caplog.text


async def test_without_gh_the_result_is_the_link_and_not_an_error(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # A developer machine usually has gh next to git, so PATH cannot be emptied of one and keep the other.
    monkeypatch.setattr(delivery_module.shutil, "which", lambda *_args, **_kwargs: None)
    _attach(repo, "git@github.com:o/r.git")

    result = await create_pull_request(str(repo), base="main", title="t")

    assert result.url is None
    assert result.reason is DeliveryFailure.GH_MISSING
    assert result.compare_url == "https://github.com/o/r/compare/main...main?expand=1"


async def test_a_local_remote_has_no_pull_request_and_no_link(repo: Path, bare_remote: Path) -> None:
    _attach(repo, bare_remote)

    result = await create_pull_request(str(repo), base="main", title="t")

    assert (result.url, result.compare_url, result.reason) == (None, None, DeliveryFailure.UNSUPPORTED_REMOTE)


@pytest.mark.parametrize(
    ("base", "title", "reason"),
    [("main", "  ", DeliveryFailure.EMPTY_MESSAGE), ("--web", "t", DeliveryFailure.INVALID_BRANCH)],
)
async def test_an_unusable_request_is_refused_before_anything_runs(
    repo: Path, base: str, title: str, reason: DeliveryFailure
) -> None:
    _attach(repo, "https://github.com/o/r.git")

    assert (await _failure(create_pull_request(str(repo), base=base, title=title))).reason is reason


@posix_only
async def test_gh_runs_git_under_the_hardened_configuration_of_the_repository(
    repo: Path, fake_gh: dict[str, Path], monkeypatch: pytest.MonkeyPatch, markers: Path
) -> None:
    """``gh`` starts ``git`` inside the repository; a program the repository names must not run there either."""
    _attach(repo, "https://github.com/o/r.git")
    (repo / "f.txt").write_text("two\n")
    subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], check=True, capture_output=True)
    git(repo, "config", "core.fsmonitor", program(markers, "fsmonitor"))
    subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], check=True, capture_output=True)
    if "fsmonitor" not in fired(markers):
        pytest.skip("this git build does not run fsmonitor for `git status`")
    clear(markers)
    monkeypatch.setenv("FAKE_GH_MODE", "git-status")

    result = await create_pull_request(str(repo), base="main", title="t")

    assert result.url == "https://github.com/o/r/pull/9"
    assert fired(markers) == set()
    environment = fake_gh["env"].read_text().splitlines()
    for line in (*_NO_PROMPT, "GH_PROMPT_DISABLED=1", "GH_NO_UPDATE_NOTIFIER=1", "GH_SPINNER_DISABLED=1", "NO_COLOR=1"):
        assert line in environment
    assert any(line.startswith("GIT_CONFIG_PARAMETERS=") and "core.fsmonitor=" in line for line in environment)


async def test_push_branch_rejects_lfs_before_network(
    repo: Path, bare_remote: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / ".gitattributes").write_text("*.bin filter=lfs diff=lfs merge=lfs -text\n", encoding="utf-8")
    git(repo, "add", ".gitattributes")
    git(repo, "commit", "-q", "-m", "enable lfs")
    _attach(repo, bare_remote)
    async def never(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("network must not be opened for LFS")
    monkeypatch.setattr(delivery_module, "run_git_network", never)
    assert (await _failure(push_branch(str(repo)))).reason is DeliveryFailure.LFS_UNSUPPORTED
