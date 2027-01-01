"""The shape of a known agent's contract: one record that every layer reads instead of keeping its own copy.

[INPUT]
- toolkits.acp.types::PermissionMode (POS: Core type definitions for the ACP runtime system)

[OUTPUT]
- Transport: How a known agent is driven: as a CLI process, over ACP, or over its own app server.
- PermissionFlags: The flags of a command line that choose what an agent may do without asking, and how they are taken out of a config's args.
- InlineConfig: A configuration an agent takes inline in one environment variable, of which the host owns some paths.
- AcpAdapter: The second package an ACP agent is installed with: the bridge that speaks ACP for an agent that does not.
- executable_stem: The bare lowercase name of a command's file, the key a command is found by.
- DriverSpec: Per-agent contract: what it is called, how it is installed, driven, logged in to and made to ask.

[POS]
What a contract is made of, not which agents have one (``registry``) nor the command lines derived from it
(``launch``). A spec that contradicts itself (an ACP agent with no permission flags, a CLI agent with a permission mode
it cannot be put in, an ACP agent that neither names the session mode it asks in nor says it has none, a blank title)
cannot be built, so a half-added agent fails when the harness is imported rather than when someone first starts it.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, get_args

from myrm_agent_harness.toolkits.acp.types import PermissionMode

# How an agent is driven: as a CLI process whose output is parsed, over the Agent Client Protocol, or over the JSON-RPC
# app server of Codex.
Transport = Literal["cli", "acp", "app_server"]

# A backend is the bare lowercase name of its executable: what a command is found by once its path and extension are gone.
_BACKEND_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")
_ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]*")
_EXACT_VERSION = re.compile(r"\d+\.\d+\.\d+")


def executable_stem(command: str) -> str:
    """The bare lowercase name of ``command``'s file, without its folder or extension: how a command is found."""
    return os.path.basename(command.strip()).lower().split(".", 1)[0]


@dataclass(frozen=True, slots=True)
class PermissionFlags:
    """The flags that choose what an agent may do without asking, spelled as its command line spells them.

    The host sets the mode itself, so a configured flag of this set is taken away: it would contradict the mode the
    user selected or walk past the host's policy. The set belongs to one agent because a flag name can mean something
    else in another CLI: a global strip would silently disable what the user asked for (gemini's own ``--sandbox``).
    """

    names: frozenset[str]  # every flag, short and long spellings alike
    value_names: frozenset[str]  # the flags that take a value, as the next arg or as ``--flag=value``

    def __post_init__(self) -> None:
        if not self.value_names <= self.names:
            msg = f"Flags that take a value must be flags of the set: {sorted(self.value_names - self.names)}"
            raise ValueError(msg)

    def strip(self, args: Sequence[str]) -> tuple[list[str], list[str]]:
        """``args`` without these flags (and the value of one that takes it), and what was removed."""
        inline_prefixes = tuple(f"{name}=" for name in self.value_names)
        kept: list[str] = []
        removed: list[str] = []
        skip_value = False
        for arg in args:
            if skip_value:
                skip_value = False
                removed.append(arg)
                continue
            if arg in self.names or arg.startswith(inline_prefixes):
                skip_value = arg in self.value_names
                removed.append(arg)
                continue
            kept.append(arg)
        return kept, removed


@dataclass(frozen=True, slots=True)
class InlineConfig:
    """A configuration an agent takes inline, as one JSON object in one environment variable, some of which the host owns.

    Each owned path is set to its value on every launch; every other key the user wrote in the same variable is kept.
    The host's permission policy is written this way, so a config cannot make the agent act without asking, and a
    config that carries other settings still works.
    """

    env: str  # the variable that carries the configuration
    owned: tuple[tuple[tuple[str, ...], str], ...]  # (key path, JSON text of the value the host sets there)

    def problems(self) -> list[str]:
        """What is wrong with this configuration, as the contract names it; empty when nothing is."""
        problems: list[str] = []
        if not _ENV_NAME.fullmatch(self.env):
            problems.append(f"the inline config variable {self.env!r} must be an environment variable name")
        if not self.owned:
            problems.append("an inline config must own at least one path")
        for path, value in self.owned:
            if not path or not all(key.strip() for key in path):
                problems.append(f"the inline config path {path!r} must name its keys")
            try:
                json.loads(value)
            except json.JSONDecodeError:
                problems.append(f"the inline config value at {path!r} is not JSON")
        return problems


@dataclass(frozen=True, slots=True)
class AcpAdapter:
    """The second package an ACP agent is installed with: the bridge that speaks ACP in the place of an agent that does not.

    The host starts the bridge and the bridge starts the agent, so the bridge is the file a turn executes and the
    version the agent reports in ``initialize``. Its release is pinned because the bridge of one maintainer is no
    release of the agent it carries.
    """

    package: str  # the npm package of the bridge
    version: str  # the exact release the host installs and judges the agent's ``minimum_version`` against
    executable: str  # the bare lowercase name of the file the package puts in the managed ``bin``

    @property
    def install_spec(self) -> str:
        """What ``npm install`` is given: the package at its pinned release."""
        return f"{self.package}@{self.version}"

    def problems(self) -> list[str]:
        """What is wrong with this adapter, as the contract names it; empty when nothing is."""
        problems: list[str] = []
        if not self.package.strip():
            problems.append("the adapter must name its npm package")
        if not _EXACT_VERSION.fullmatch(self.version):
            problems.append(f"the adapter version {self.version!r} must be one exact release such as 1.2.3")
        if not _BACKEND_NAME.fullmatch(self.executable):
            problems.append("the adapter executable must be the bare lowercase name of its file")
        return problems


@dataclass(frozen=True, slots=True)
class DriverSpec:
    """Everything the host knows about one agent: its names, its install, its login, its launch and its permissions.

    Paths are resolved against a supplied environment so the control plane can relocate a CLI's home (e.g.
    ``CODEX_HOME`` → ``/persistent/.codex``) without any change here.
    """

    # The bare name of the executable; the key every other layer finds the agent by.
    backend: str
    # What a person calls it ("Claude Code"): the label of the button that adds it.
    title: str
    # The name an agent added from this entry starts with, and what the model is told it is.
    default_name: str
    description: str
    # The npm package the toolchain installs it from.
    npm_package: str
    home_env: str  # env var that relocates the CLI home dir
    home_dir: str  # default home subdir under $HOME (e.g. ".codex")
    credential_files: tuple[str, ...]  # candidate credential filenames within the home dir
    # Args appended to the command to start login; empty: the CLI asks to sign in when it starts.
    login_args: tuple[str, ...]
    logout_args: tuple[str, ...] | None  # args that make the CLI remove its own login, wherever it keeps it
    api_key_env: tuple[str, ...]  # provider key env names used in api_key mode
    # The transport the agent's own contract calls for, and the args that start it that way (never permission flags,
    # except the one an ACP agent needs to ask at all): a CLI agent's baseline headless invocation; the flag that puts
    # an ACP agent in ACP mode, then the one that makes it ask the host before it acts (its own settings may default
    # to a mode that never asks); the subcommand that starts an app server.
    transport: Transport = "cli"
    launch_args: tuple[str, ...] = ()
    # The session mode an ACP agent reports once it asks the host; anything else in ``safe`` mode is not left standing.
    # An agent outside the contract has its host declare that mode as ``RuntimeConfig.ask_mode``.
    acp_ask_mode: str | None = None
    # The agent has no mode in which it asks the host before it acts, so nothing a session reports could show that it
    # does: ``safe`` is refused before it is started and only ``allow_all`` runs it. Declared instead of ``acp_ask_mode``.
    acp_no_ask_proof: bool = False
    # An ACP agent that does not speak ACP itself is reached through a bridge package installed beside it. A command
    # named after the agent or after the bridge finds this contract, and a turn starts the bridge.
    adapter: AcpAdapter | None = None
    # The oldest version of an ACP agent the host speaks to, as the agent says it in ``initialize`` (the bridge's, for
    # an agent with an ``adapter``); an older one is refused when a turn starts it. Every ACP agent is driven by the
    # same runtime, so what a version is too old for is a fact of the agent and is kept here; Codex's floor stays with
    # its own protocol.
    minimum_version: tuple[int, int, int] | None = None
    # An ACP agent that takes ``additionalDirectories`` only when it creates a session: a resumed session keeps the
    # folders it was created with, so the host hands it none (a turn that names folders says so with a
    # ``roots_not_attached`` status update) rather than run a turn in folders it no longer names.
    roots_at_create_only: bool = False
    # An ACP agent whose adapter keeps one session index in the process's own home, shared by every account: a session
    # id in that index does not say which account made it. A host trusts such a record only with the account that
    # created it, and reads none of the agent's conversations (an import would spawn the agent outside the ask gate).
    bridge_state: bool = False
    # The args that make the CLI report its own login state; empty: it has no such command.
    login_probe: tuple[str, ...] = ()
    # The login for a browser on another machine than the CLI: a loopback callback cannot reach it from there, so the
    # CLI is asked for the flow that works from anywhere. Empty: ``login_args`` already works from anywhere.
    remote_login_args: tuple[str, ...] = ()
    # What a home of its own needs beyond ``home_env``. ``home_env_is_base``: the variable stands in for ``$HOME``, so
    # the CLI's state lives in ``<value>/<home_dir>`` rather than in the value itself. ``isolation_env``: variables that
    # keep the login inside the home; a CLI that keeps it in the operating system's keychain unless told otherwise
    # shares one login between every home.
    home_env_is_base: bool = False
    isolation_env: tuple[tuple[str, str], ...] = ()
    # The home under ``$HOME`` when ``home_env`` is unset, where it is not ``home_dir``: OpenCode keeps its data under the
    # XDG data directory (``~/.local/share/opencode``), and the variable names that directory's parent.
    default_home_dir: str = ""
    # Variables the host sets last on every launch, over whatever ``config.env`` says: a setting the host relies on
    # (an agent's own auto-update, which would replace the version the contract was checked against) cannot be turned back on.
    host_env: tuple[tuple[str, str], ...] = ()
    # A configuration the agent takes inline in one variable, of which the host owns some paths (see ``InlineConfig``).
    inline_config: InlineConfig | None = None
    # A file of the home, and the text it must hold, that a login needs on top of its credential file: Kimi Code answers
    # ``-32000`` to a token whose provider settings are missing, so the token alone does not say the agent is logged in.
    login_marker: tuple[str, str] | None = None
    # The flags the host owns, taken out of a config's args: every CLI and ACP agent has them, an app-server agent is
    # given its approval policy with every turn so no flag of a config can reach it.
    permission_flags: PermissionFlags | None = None
    # For a CLI agent, which args put it in each permission mode; it has nobody to ask, so the mode is a flag.
    permission_mode_args: tuple[tuple[PermissionMode, tuple[str, ...]], ...] = ()
    # The agent connects to no MCP server (the shared memory is one) in a folder it has not been told to trust.
    mcp_needs_trusted_folder: bool = False
    # How a name that merely carries the backend finds the agent (``driver_for``): anywhere in the name by default
    # (``codex-cli``, ``claude-code``). A short backend such as ``pi`` would also be found in ``copilot``, so it is
    # found only as a word: ``pi-acp`` and ``my-pi-wrapper`` are the agent, ``copilot`` and ``pi2`` are not.
    match_whole_word: bool = False

    def __post_init__(self) -> None:
        problems = self._contradictions()
        if problems:
            msg = f"The contract of {self.backend!r} contradicts itself: {'; '.join(problems)}"
            raise ValueError(msg)

    def _contradictions(self) -> list[str]:
        problems: list[str] = []
        if not _BACKEND_NAME.fullmatch(self.backend):
            problems.append("the backend must be the bare lowercase name of its executable")
        texts = (
            ("title", self.title),
            ("default_name", self.default_name),
            ("description", self.description),
            ("npm_package", self.npm_package),
        )
        if blank := [name for name, text in texts if not text.strip()]:
            problems.append(f"{', '.join(blank)} must not be blank")

        if self.transport == "app_server":
            if self.permission_flags is not None:
                problems.append(
                    "an app-server agent takes its approval policy with every turn, so it has no permission flags"
                )
        elif self.permission_flags is None:
            problems.append(
                "a CLI or ACP agent needs permission_flags, or a configured flag could contradict the host's mode"
            )

        if self.transport == "cli":
            problems.extend(self._mode_args_problems())
        elif self.permission_mode_args:
            problems.append("only a CLI agent has permission_mode_args: any other asks the host or is given its policy")

        problems.extend(self._acp_only_problems())
        if self.transport != "acp" and self.minimum_version is not None:
            problems.append(
                "only an ACP agent has a minimum_version: an app server's floor stays with its protocol, "
                "and a CLI agent has no handshake that says its version"
            )
        if self.roots_at_create_only and self.transport != "acp":
            problems.append("only an ACP agent takes extra folders in its session (roots_at_create_only)")
        if self.bridge_state and (self.transport != "acp" or self.adapter is None):
            problems.append("only an ACP agent run through an adapter has bridge_state (the index its adapter keeps)")
        speaks_acp_itself = self.transport == "acp" and self.adapter is None
        if (self.transport == "app_server" or speaks_acp_itself) and not self.launch_args:
            problems.append(
                "an ACP agent without an adapter, or an app-server agent, needs the launch_args that start it that way"
            )
        if any(not _ENV_NAME.fullmatch(name) for name, _ in self.host_env):
            problems.append("host_env names must be environment variable names")
        if self.inline_config is not None:
            problems.extend(self.inline_config.problems())
        if self.login_marker is not None:
            marker_file, marker_text = self.login_marker
            if not self.credential_files:
                problems.append("a login marker refines the credential files, so the agent needs some")
            if Path(marker_file).is_absolute() or ".." in Path(marker_file).parts or not marker_text.strip():
                problems.append("a login marker names a file inside the home and the text that file must hold")
        return problems

    def _acp_only_problems(self) -> list[str]:
        """What only an ACP agent has (its proof that it asks, its adapter) and what is wrong with it."""
        if self.transport != "acp":
            only = (
                (self.acp_ask_mode is not None, "an acp_ask_mode"),
                (self.acp_no_ask_proof, "an acp_no_ask_proof"),
                (self.adapter is not None, "an adapter"),
            )
            return [f"only an ACP agent has {what}" for declared, what in only if declared]
        problems = self._ask_proof_problems()
        if self.adapter is not None:
            problems.extend(self.adapter.problems())
            if self.adapter.executable == self.backend:
                problems.append(
                    "the adapter is another executable than the agent's own, or no command could tell them apart"
                )
        return problems

    def _ask_proof_problems(self) -> list[str]:
        """What is wrong with the proof an ACP agent gives that it asks: one session mode, or the declaration of none."""
        if self.acp_no_ask_proof:
            both = "an ACP agent shows that it asks by one session mode (acp_ask_mode) or declares it has none"
            return [f"{both} (acp_no_ask_proof), not both"] if self.acp_ask_mode is not None else []
        if (self.acp_ask_mode or "").strip():
            return []
        return [
            "an ACP agent needs the session mode it reports once it asks the host (acp_ask_mode), "
            "or the declaration that it has none (acp_no_ask_proof)"
        ]

    def _mode_args_problems(self) -> list[str]:
        """What is wrong with the way a CLI agent is put in each permission mode."""
        modes = [mode for mode, _ in self.permission_mode_args]
        if sorted(modes) != sorted(get_args(PermissionMode)):
            return [f"a CLI agent maps every permission mode exactly once, not {modes}"]
        flags = self.permission_flags.names if self.permission_flags is not None else frozenset()
        return [
            f"the args of mode {mode!r} must start with a flag of permission_flags, or a configured one would repeat it"
            for mode, args in self.permission_mode_args
            if not args or args[0] not in flags
        ]

    @property
    def install_packages(self) -> tuple[str, ...]:
        """The npm packages an install gives npm: the agent's own, then its adapter at its pinned release when it has one."""
        return (self.npm_package,) if self.adapter is None else (self.npm_package, self.adapter.install_spec)

    def resolve_home(self, env: Mapping[str, str]) -> Path:
        """Resolve the CLI home directory, honouring the relocation variable if set."""
        override = env.get(self.home_env)
        if override:
            base = Path(override).expanduser()
            return base / self.home_dir if self.home_env_is_base else base
        home = env.get("HOME") or os.path.expanduser("~")
        return Path(home) / (self.default_home_dir or self.home_dir)

    @property
    def relocation_vars(self) -> tuple[str, ...]:
        """The variables that relocate this CLI's home and keep its login inside it."""
        return (self.home_env, *(name for name, _ in self.isolation_env))

    def isolated_env(self, root: Path) -> dict[str, str]:
        """The environment that makes this CLI keep all its state and its login under ``root``."""
        return {self.home_env: str(root), **dict(self.isolation_env)}

    def resolve_credential_paths(self, env: Mapping[str, str]) -> list[Path]:
        """Candidate credential file paths in priority order."""
        base = self.resolve_home(env)
        return [base / name for name in self.credential_files]

    def login_marker_path(self, env: Mapping[str, str]) -> tuple[Path, str] | None:
        """The file of the home that must hold the login marker, and the text it must hold; ``None`` without a marker."""
        if self.login_marker is None:
            return None
        name, text = self.login_marker
        return self.resolve_home(env) / name, text

    def login_command(self, *, remote: bool) -> tuple[str, ...]:
        """The args that start the login, for a browser on another machine than the CLI when ``remote``."""
        return self.remote_login_args if remote and self.remote_login_args else self.login_args

    @property
    def permission_modes(self) -> tuple[str, ...]:
        """The permission modes a CLI agent can be put in; none for an agent that is not driven as a CLI process."""
        return tuple(mode for mode, _ in self.permission_mode_args)

    def permission_args(self, mode: str) -> tuple[str, ...] | None:
        """The args that put a CLI agent in ``mode``; ``None`` for a mode it has no mapping for."""
        return next((args for name, args in self.permission_mode_args if name == mode), None)

    def strip_permission_flags(self, args: Sequence[str]) -> tuple[list[str], list[str]]:
        """``args`` without the permission flags the host owns for this agent, and what was removed."""
        if self.permission_flags is None:
            return list(args), []
        return self.permission_flags.strip(args)
