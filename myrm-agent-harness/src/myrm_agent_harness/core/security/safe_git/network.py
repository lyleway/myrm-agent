"""The one deliberate exception to the offline hardened argv: a command the user started that must reach a remote.

[INPUT]
- query: GitHardeningError / query_git (POS: one short ``git config`` listing of the user's own credential configuration)

[OUTPUT]
- NETWORK_TRANSPORTS: the transports a user-started command may be allowed to use
- NETWORK_GIT_ENV: environment that makes a credential, passphrase or host-key request fail instead of prompting
- network_config: the fixed ``-c`` overrides with the named transports opened and the user's own credential helpers back

[POS]
``HARDENED_GIT_CONFIG`` keeps git offline and credential-less because a repository can name programs and hosts. A push
or a pull request is different in one respect: the user asked for it, to a remote they were shown. It still must not
run what the *repository* chose, so the profile changes only what the user owns:

- the named transports are opened (``protocol.<name>.allow=always`` outranks a repository's own ``never``); every
  other transport, ``ext`` and ``git`` above all (``ext::`` runs the program its URL names), stays closed;
- ``credential.helper`` stays blank (which drops the repository's helpers, URL-scoped ones included), then the helpers
  and ``core.sshCommand`` found in the **system and global** configuration are put back in their original order, so
  ``gh auth setup-git``, the keychain helpers and a custom ssh command keep working;
- hooks, signing programs, fsmonitor, filters and the layout proof are exactly those of the offline argv.

``http`` is not offered: a push over it sends the credential in clear text.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from types import MappingProxyType

from .query import GitHardeningError, query_git

__all__ = ["NETWORK_GIT_ENV", "NETWORK_TRANSPORTS", "network_config"]

NETWORK_TRANSPORTS = frozenset({"https", "ssh", "file"})

# An askpass program would open a window nobody is watching; ``GIT_ASKPASS`` set to nothing also stops git from
# falling back to ``SSH_ASKPASS``, and ``SSH_ASKPASS_REQUIRE=never`` stops ssh from using one for a passphrase.
NETWORK_GIT_ENV: Mapping[str, str] = MappingProxyType(
    {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_ASKPASS": "", "SSH_ASKPASS_REQUIRE": "never"}
)

# Scopes that belong to the user, not to the folder.
_USER_SCOPES = frozenset({"system", "global"})
_USER_KEY_PATTERN = r"^(credential\..+|core\.sshcommand)$"
_SSH_COMMAND_KEY = "core.sshcommand"
_DEFAULT_SSH_COMMAND = "ssh"
# git reports "no such key" (1) or "config git itself refuses" (128): the user configured nothing to put back.
_NOTHING_TO_LIST_EXIT_CODES = frozenset({1, 128})


def _user_settings(repo_dir: str, env: Mapping[str, str] | None) -> tuple[list[str], str | None]:
    """The user's credential settings, ready to replay as ``key=value`` in their original order, and the last
    ``core.sshCommand`` of the system and global configuration."""
    completed = query_git(
        repo_dir,
        env,
        ("config", "--show-scope", "-z", "--get-regexp", _USER_KEY_PATTERN),
        purpose="list the user's git credential configuration",
    )
    if completed.returncode in _NOTHING_TO_LIST_EXIT_CODES:
        return [], None
    if completed.returncode != 0:
        raise GitHardeningError(
            f"Cannot list the user's git credential configuration in {repo_dir}: git exited with {completed.returncode}"
        )
    fields = completed.stdout.decode("utf-8", "surrogateescape").split("\0")
    if fields and fields[-1] == "":
        fields.pop()
    if len(fields) % 2:
        raise GitHardeningError(f"Unexpected git configuration listing in {repo_dir}")

    replay: list[str] = []
    ssh_command: str | None = None
    for scope, entry in zip(fields[0::2], fields[1::2], strict=True):
        if scope not in _USER_SCOPES:
            continue
        key, _, value = entry.partition("\n")
        if key == _SSH_COMMAND_KEY:
            ssh_command = value
        elif "=" not in key:  # ``-c key=value`` splits on the first ``=``; such a key cannot be replayed
            replay.append(f"{key}={value}")
    return replay, ssh_command


def network_config(
    hardened: Sequence[str], transports: Collection[str], repo_dir: str, env: Mapping[str, str] | None
) -> tuple[str, ...]:
    """*hardened* with *transports* opened and the user's own credential helpers and ssh command restored.

    Raises ``ValueError`` for a transport outside ``NETWORK_TRANSPORTS`` and ``GitHardeningError`` when the user's
    configuration cannot be read.
    """
    opened = frozenset(transports)
    if not opened <= NETWORK_TRANSPORTS:
        raise ValueError(f"transports must be among {sorted(NETWORK_TRANSPORTS)}, got {sorted(opened)}")
    replay, ssh_command = _user_settings(repo_dir, env)
    config: list[str] = []
    for item in hardened:
        key = item.partition("=")[0]
        transport = key.removeprefix("protocol.").removesuffix(".allow") if key.startswith("protocol.") else ""
        if transport in opened:
            config.append(f"protocol.{transport}.allow=always")
        elif key == "core.sshCommand" and "ssh" in opened:
            config.append(f"core.sshCommand={ssh_command or _DEFAULT_SSH_COMMAND}")
        else:
            config.append(item)
    config.extend(replay)
    return tuple(config)
