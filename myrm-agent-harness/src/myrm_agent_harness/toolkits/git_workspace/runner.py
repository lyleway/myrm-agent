"""Run one git command in a repository the host did not write: hardened, never waiting for a person, bounded in time.

[INPUT]
- core.security.safe_git (POS: the hardened argv, its no-prompt environment and the network profile)
- utils.os_compat (POS: start a child in a process group of its own, and end that whole group)

[OUTPUT]
- git_environment: the process environment with the C locale and every prompt switched off
- run_git: one offline command, through the hardened argv
- run_git_network: one command the user started that must reach a remote, through the network profile
- run_process: one process under the same limits (a ``gh`` or a setup command), killed as a group on timeout
- delivery_errors: turn a timeout or a refused repository inside a delivery step into the ``DeliveryError`` to report
- MAX_OUTPUT_BYTES: how much of a pipe is kept; the rest is read and dropped
- merge_lock: the per-repository lock that serialises commands writing one shared index

[POS]
The one place this toolkit starts a process. A folder that arrives with its ``.git`` directory can name programs
(hooks, filters, merge drivers, fsmonitor) and hosts, so every command goes through ``hardened_git_argv``; a command
that must reach a remote opts in per transport and can only be called with transports the caller names. The child
leads a session of its own with no stdin, so it can neither read from nor prompt on a terminal, and a timeout ends the
whole group instead of leaving a grandchild that holds the pipes open. Output is kept up to a cap and flagged when it was
cut: a repository with millions of untracked files, or a setup command that prints without end, cannot grow the host's
memory.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import Collection, Iterator, Mapping, Sequence

from myrm_agent_harness.core.security.bounded_communicate import communicate_bounded
from myrm_agent_harness.core.security.safe_git import (
    HARDENED_GIT_ENV,
    NETWORK_GIT_ENV,
    GitHardeningError,
    hardened_git_argv_async,
)
from myrm_agent_harness.utils.os_compat import get_process_group_kwargs, kill_spawned_group

from .types import MESSAGE_CHARS, DeliveryError, DeliveryFailure, ProcessResult

__all__ = [
    "MAX_OUTPUT_BYTES",
    "delivery_errors",
    "git_environment",
    "merge_lock",
    "run_git",
    "run_git_network",
    "run_process",
]

# Per pipe. Everything this toolkit reads from a command is short (a status line, an object id, one blob of at most
# 256 KiB) except the listings of a repository and a setup command's log, which both survive a cut.
MAX_OUTPUT_BYTES = 1024 * 1024

_MERGE_LOCKS: dict[str, asyncio.Lock] = {}


def merge_lock(repo_dir: str) -> asyncio.Lock:
    """One lock per repository: git writes the shared index of the checkout, so two merges into it race ("Unable to
    write index"); unrelated repositories still run in parallel."""
    key = os.path.realpath(repo_dir)
    lock = _MERGE_LOCKS.get(key)
    if lock is None:
        lock = _MERGE_LOCKS[key] = asyncio.Lock()
    return lock


def git_environment(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """The process environment, read now, with the C locale (git's messages stay byte-stable on any host), optional
    index locks disabled for read-only commands, and nothing that waits for a credential prompt."""
    return {
        **os.environ,
        "LANG": "C",
        "LC_ALL": "C",
        "GIT_OPTIONAL_LOCKS": "0",
        **HARDENED_GIT_ENV,
        **(extra or {}),
    }


@contextlib.contextmanager
def delivery_errors() -> Iterator[None]:
    """Inside a delivery step, a command that ran out of time or a repository git cannot be run in safely becomes the
    ``DeliveryError`` a person is told about, not an exception of the process layer."""
    try:
        yield
    except TimeoutError as exc:
        raise DeliveryError(DeliveryFailure.TIMEOUT) from exc
    except GitHardeningError as exc:
        raise DeliveryError(DeliveryFailure.UNSAFE_REPOSITORY, str(exc)[:MESSAGE_CHARS]) from exc


async def run_process(
    argv: Sequence[str], *, cwd: str, env: Mapping[str, str], timeout: float, max_bytes: int = MAX_OUTPUT_BYTES
) -> ProcessResult:
    """Run *argv* in *cwd*, keeping at most *max_bytes* of each pipe (``truncated`` says when more was written).

    Raises ``TimeoutError`` after *timeout* seconds, with the process group already ended.
    """
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
        env=dict(env),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **get_process_group_kwargs(),
    )

    async def end_group() -> None:
        # Timeout or cancellation: end the group, or a grandchild keeps the pipes open and this call waiting.
        kill_spawned_group(process.pid)

    output = await communicate_bounded(process, timeout=timeout, on_abort=end_group, max_bytes=max_bytes)
    return ProcessResult(
        list(argv),
        process.returncode if process.returncode is not None else -1,
        output.stdout.decode("utf-8", "replace"),
        output.stderr.decode("utf-8", "replace"),
        truncated=output.truncated,
    )


async def run_git(
    args: Sequence[str],
    *,
    cwd: str,
    timeout: float,
    config: Sequence[str] = (),
    max_bytes: int = MAX_OUTPUT_BYTES,
    literal_pathspecs: bool = False,
) -> ProcessResult:
    """Run one git command in *cwd* with the hardened argv, keeping at most *max_bytes* of each pipe.

    The folder may have arrived with its ``.git`` directory, whose config can name programs (hooks, filters, merge
    drivers, fsmonitor) and, through a partial clone, remotes to fetch from; none of them may run here, outside any
    agent sandbox. Raises ``GitHardeningError`` (an ``OSError``) when the config cannot be neutralised.
    """
    env = git_environment({"GIT_LITERAL_PATHSPECS": "1"} if literal_pathspecs else None)
    argv = await hardened_git_argv_async(args, repo_dir=cwd, env=env, config=config)
    return await run_process(argv, cwd=cwd, env=env, timeout=timeout, max_bytes=max_bytes)


async def run_git_network(
    args: Sequence[str], *, cwd: str, timeout: float, transports: Collection[str], config: Sequence[str] = ()
) -> ProcessResult:
    """``run_git`` for a command the user started that must reach a remote: only *transports* open, the user's own
    credential helpers and ssh command are used instead of the repository's, and a credential or host-key request
    fails instead of prompting."""
    env = git_environment(NETWORK_GIT_ENV)
    argv = await hardened_git_argv_async(args, repo_dir=cwd, env=env, config=config, transports=transports)
    return await run_process(argv, cwd=cwd, env=env, timeout=timeout)
