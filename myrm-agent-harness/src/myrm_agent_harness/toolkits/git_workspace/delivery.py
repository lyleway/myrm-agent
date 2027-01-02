"""Deliver a branch: show where it would go, push it, open a pull request when the machine can.

[INPUT]
- lfs::tracks_lfs (POS: refuse pushing Git LFS repositories before opening the network)
- runner::run_git / run_git_network / run_process / git_environment (POS: every process, under the hardened profile)
- remote (POS: which transport a remote URL needs, what a person may be shown, where to open a pull request by hand)
- core.security.safe_git (POS: the hardened argv, whose configuration the ``gh`` child process inherits)

[OUTPUT]
- resolve_push_target: the remote and URL a push of the current branch would go to, for a person to confirm
- push_branch: ``git push --set-upstream`` of the current branch over the one transport its remote needs
- create_pull_request: ``gh pr create`` when ``gh`` is installed and signed in, otherwise the link to open one by hand

[POS]
The delivery half of ``toolkits.git_workspace``, for an action a *person* started: the host shows the target, the person
confirms, the push runs with that person's own git credentials. It never forces (a rejected push stays rejected), never
runs a hook of the repository, and refuses a push whose target changed since it was shown. ``gh`` is an external
program that runs ``git`` inside the repository, so it inherits the hardened configuration through the environment: a
repository that could not run a program during a commit cannot run one during a pull request either.
"""

from __future__ import annotations

import logging
import re
import shutil

from myrm_agent_harness.core.security.safe_git import NETWORK_GIT_ENV, hardened_git_argv_async

from .lfs import tracks_lfs
from .remote import RemoteLocation, compare_url, display_url, parse_remote_url, web_url
from .runner import delivery_errors, git_environment, run_git, run_git_network, run_process
from .types import MESSAGE_CHARS, DeliveryError, DeliveryFailure, PullRequestResult, PushTarget
from .worktree import is_valid_branch_name

__all__ = ["create_pull_request", "push_branch", "resolve_push_target"]

logger = logging.getLogger(__name__)

PUSH_TIMEOUT = 120.0
PULL_REQUEST_TIMEOUT = 60.0
_REMOTE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_PULL_REQUEST_URL = re.compile(r"https?://\S+/pull/\d+")
_URL_CREDENTIALS = re.compile(r"(?<=://)[^/@\s]+@")
_GH_ENV = {"GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1", "GH_SPINNER_DISABLED": "1"}

_PUSH_FAILURES: tuple[tuple[DeliveryFailure, tuple[str, ...]], ...] = (
    (DeliveryFailure.UNSUPPORTED_REMOTE, ("not allowed",)),
    (
        DeliveryFailure.AUTH_REQUIRED,
        (
            "permission denied",
            "authentication failed",
            "could not read username",
            "could not read password",
            "terminal prompts disabled",
            "host key verification failed",
            "the requested url returned error: 401",
            "the requested url returned error: 403",
        ),
    ),
    (DeliveryFailure.REJECTED, ("non-fast-forward", "fetch first", "[rejected]", "[remote rejected]")),
    (
        DeliveryFailure.NETWORK,
        ("could not resolve host", "unable to access", "connection refused", "network is unreachable", "timed out"),
    ),
)


def _redact(text: str) -> str:
    """*text* without the user name and password of any URL in it: git and ``gh`` print the URL they were given."""
    return _URL_CREDENTIALS.sub("", text)


def _classify_push_failure(stderr: str) -> DeliveryFailure:
    lower = stderr.lower()
    for reason, needles in _PUSH_FAILURES:
        if any(needle in lower for needle in needles):
            return reason
    return DeliveryFailure.ERROR


async def _current_branch(worktree_path: str) -> str:
    with delivery_errors():
        result = await run_git(("symbolic-ref", "--short", "-q", "HEAD"), cwd=worktree_path, timeout=10)
    branch = result.stdout.strip()
    if result.returncode != 0 or not branch:
        raise DeliveryError(DeliveryFailure.DETACHED_HEAD)
    if not is_valid_branch_name(branch):
        raise DeliveryError(DeliveryFailure.INVALID_BRANCH, branch[:MESSAGE_CHARS])
    return branch


async def _resolve(worktree_path: str, remote: str) -> tuple[PushTarget, RemoteLocation]:
    if not _REMOTE_NAME.match(remote):
        raise DeliveryError(DeliveryFailure.NO_REMOTE, "Invalid remote name")
    with delivery_errors():
        result = await run_git(("remote", "get-url", "--push", remote), cwd=worktree_path, timeout=10)
    raw = result.stdout.strip()
    if result.returncode != 0 or not raw:
        raise DeliveryError(DeliveryFailure.NO_REMOTE, f"No remote named {remote}")
    location = parse_remote_url(raw)
    if location is None:
        raise DeliveryError(DeliveryFailure.UNSUPPORTED_REMOTE, display_url(raw)[:MESSAGE_CHARS])
    return PushTarget(remote, display_url(raw), web_url(location)), location


async def resolve_push_target(worktree_path: str, remote: str = "origin") -> PushTarget:
    """Where a push of *worktree_path*'s branch to *remote* would go, with credentials left out of the URL.

    Raises ``DeliveryError`` (``NO_REMOTE``, ``UNSUPPORTED_REMOTE``) when there is nothing this toolkit pushes to, and
    ``TIMEOUT`` or ``UNSAFE_REPOSITORY`` when git could not be read or run safely.
    """
    return (await _resolve(worktree_path, remote))[0]


async def push_branch(
    worktree_path: str, *, remote: str = "origin", expected_url: str | None = None, timeout: float = PUSH_TIMEOUT
) -> PushTarget:
    """Push the current branch to *remote* and make it the branch's upstream; returns the target pushed to.

    *expected_url* is the URL a person was shown (``resolve_push_target``); a remote that points elsewhere now raises
    ``REMOTE_CHANGED`` instead of sending the commits there. Never forces. Raises ``DeliveryError`` whose reason says
    what to tell the user: ``AUTH_REQUIRED``, ``REJECTED`` (the remote has commits this branch lacks), ``NETWORK``,
    ``TIMEOUT``…
    """
    branch = await _current_branch(worktree_path)
    target, location = await _resolve(worktree_path, remote)
    if expected_url is not None and target.url != expected_url:
        raise DeliveryError(DeliveryFailure.REMOTE_CHANGED, target.url[:MESSAGE_CHARS])
    refspec = f"refs/heads/{branch}:refs/heads/{branch}"
    with delivery_errors():
        if await tracks_lfs(worktree_path):
            raise DeliveryError(DeliveryFailure.LFS_UNSUPPORTED)
        result = await run_git_network(
            ("push", "--set-upstream", remote, refspec),
            cwd=worktree_path,
            timeout=timeout,
            transports=(location.transport,),
        )
    if result.returncode != 0:
        stderr = _redact(result.stderr.strip())
        raise DeliveryError(_classify_push_failure(stderr), stderr[-MESSAGE_CHARS:])
    return target


def _single_quote(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


async def _gh_environment(worktree_path: str) -> dict[str, str]:
    """The environment ``gh`` runs in: no prompt of any kind, and the hardened git configuration (the fixed keys and
    the programs this repository names) handed to every ``git`` that ``gh`` starts."""
    env = git_environment({**NETWORK_GIT_ENV, **_GH_ENV})
    argv = await hardened_git_argv_async(("status",), repo_dir=worktree_path, env=env)
    settings = [argv[index + 1] for index, token in enumerate(argv) if token == "-c"]
    env["GIT_CONFIG_PARAMETERS"] = " ".join(_single_quote(item) for item in settings)
    return env


def _classify_gh_failure(output: str) -> DeliveryFailure:
    lower = output.lower()
    if "already exists" in lower:
        return DeliveryFailure.PR_EXISTS
    if any(needle in lower for needle in ("gh auth login", "authentication", "http 401", "not logged")):
        return DeliveryFailure.GH_UNAUTHENTICATED
    return DeliveryFailure.ERROR


async def create_pull_request(
    worktree_path: str,
    *,
    base: str,
    title: str,
    body: str = "",
    remote: str = "origin",
    timeout: float = PULL_REQUEST_TIMEOUT,
) -> PullRequestResult:
    """Open a pull request of the current branch (already pushed) into *base*.

    A machine without a signed-in ``gh`` is not an error: the result carries the reason and, on a host that has one,
    the link to open the pull request by hand. Raises ``DeliveryError`` only when the request itself is unusable
    (empty title, invalid *base*, no remote, detached HEAD) or git cannot be read safely.
    """
    if not title.strip():
        raise DeliveryError(DeliveryFailure.EMPTY_MESSAGE)
    if not is_valid_branch_name(base):
        raise DeliveryError(DeliveryFailure.INVALID_BRANCH, base[:MESSAGE_CHARS])
    branch = await _current_branch(worktree_path)
    _, location = await _resolve(worktree_path, remote)
    fallback = compare_url(location, base, branch)
    if location.host is None:
        return PullRequestResult(None, None, DeliveryFailure.UNSUPPORTED_REMOTE)
    gh = shutil.which("gh")
    if gh is None:
        return PullRequestResult(None, fallback, DeliveryFailure.GH_MISSING)
    # ``--flag=value`` keeps a title or body that starts with ``-`` from being read as another option.
    argv = [
        gh,
        "pr",
        "create",
        f"--repo={location.host}/{location.path}",
        f"--head={branch}",
        f"--base={base}",
        f"--title={title}",
        f"--body={body}",
    ]
    try:
        result = await run_process(argv, cwd=worktree_path, env=await _gh_environment(worktree_path), timeout=timeout)
    except TimeoutError:
        return PullRequestResult(None, fallback, DeliveryFailure.TIMEOUT)
    except OSError as exc:  # includes GitHardeningError
        logger.warning("gh pr create could not run in %s: %s", worktree_path, exc)
        return PullRequestResult(None, fallback, DeliveryFailure.ERROR)
    output = f"{result.stdout}\n{result.stderr}"
    found = _PULL_REQUEST_URL.findall(output)
    if result.returncode == 0 and found:
        return PullRequestResult(found[-1], fallback)
    reason = _classify_gh_failure(output)
    if reason is DeliveryFailure.PR_EXISTS and found:
        return PullRequestResult(found[-1], fallback, reason)
    logger.warning(
        "gh pr create failed in %s (rc=%d): %s", worktree_path, result.returncode, _redact(output.strip())[:200]
    )
    return PullRequestResult(None, fallback, reason)
