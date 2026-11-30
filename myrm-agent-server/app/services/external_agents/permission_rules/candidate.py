"""What a request would need a standing rule to say, read from the request as the agent sent it.

[INPUT]
- myrm_agent_harness.toolkits.acp.types::PermissionRequest (POS: 外部 Agent 委托协议：权限请求)
- myrm_agent_harness.agent.security.engine::evaluate_tool_call (POS: 权限引擎对一次工具调用的裁决)
- myrm_agent_harness.agent.security.types::PermissionAction, SecurityConfig (POS: 引擎的裁决与生效配置)
- myrm_agent_harness.core.security.path::is_canonical_subpath, opened_path, is_sensitive_file, is_protected_instruction_file, is_executable_git_metadata_file, is_evidence_readonly_file (POS: 工具实际打开的文件，与规范路径的包含判断，以及引擎自己守护的文件)
- myrm_agent_harness.core.security.tool_registry::names_host_file, typed_file_args (POS: 文件工具的路径参数)
- .execution_bearing::is_execution_bearing (POS: 编辑规则不覆盖的文件)
- .model::RULE_TTL_SECONDS, RuleKind (POS: 规则的值类型)

[OUTPUT]
- RuleCandidate: the one standing rule a request qualifies for, with what the person is told about it
- assess: the candidate of a request, or ``None`` when the request must be asked every time
- shown_whole: whether the person was shown everything the candidate would stand for
- MAX_EDIT_PATHS, MAX_COMMAND_CHARS

[POS]
Admission to the rules layer. A request qualifies for a rule only by what the agent sent: the raw ``input`` and ``paths``,
never the bounded copy the approval card shows (a command cut at 2,000 characters or a path list cut at 20 would let a
rule agree to what nobody read). Everything that is not plainly covered is ``None``, which means asking, as today.
``delete``, ``move`` and every kind that is neither ``edit`` nor ``execute`` are never covered, and neither is a request
that asks for more than the action (a sandbox switched off, a folder granted, network access).
An ``edit`` is covered when the permission engine would let the agent's own file tool write the files, they all lie in
the folders of this chat (and none of those holds the home folder), none is a file a tool runs unasked or one the engine
guards by itself (secrets, instruction files, git hooks), and the request names the same files in its input as in its
``paths``. An ``execute`` is covered only as the one request it is: a plain
command (no character the shell reads as more than text) and the rest of the request, equal to the end. Nothing is a
prefix, a pattern or a wildcard.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, TypeGuard

from myrm_agent_harness.agent.security.engine import evaluate_tool_call
from myrm_agent_harness.agent.security.types import PermissionAction
from myrm_agent_harness.core.security.path import (
    is_canonical_subpath,
    is_evidence_readonly_file,
    is_executable_git_metadata_file,
    is_protected_instruction_file,
    is_sensitive_file,
    opened_path,
)
from myrm_agent_harness.core.security.tool_registry import names_host_file, typed_file_args

from .execution_bearing import is_execution_bearing
from .model import RULE_TTL_SECONDS, RuleKind

if TYPE_CHECKING:
    from myrm_agent_harness.agent.security.types import SecurityConfig
    from myrm_agent_harness.toolkits.acp.types import PermissionRequest

# More files than a person checks at a glance, and fewer than the 20 changes an agent's patch is cut at (a larger
# patch reaches the host cut, so its missing files cannot be judged).
MAX_EDIT_PATHS: Final = 10
MAX_COMMAND_CHARS: Final = 300

# Text and nothing the shell reads as more: no quote, expansion, glob, home, brace, operator or redirect, no newline.
_PLAIN_COMMAND = re.compile(r"[A-Za-z0-9_./:=@%+, -]+")
# What an agent writes for the person's eyes only; every other field of a request is part of what is allowed.
_DISPLAY_ONLY_FIELDS: Final = frozenset({"description", "reason"})
# Fields that ask for more than the action (a granted root, a sandbox switched off, extra permissions, network access).
_ESCALATION = re.compile(r"grant|sandbox|escalat|privilege|permission|network", re.IGNORECASE)
_PATCH_KINDS: Final = frozenset({"add", "update"})
_LABEL_CHARS: Final = 500
_SCAN_DEPTH: Final = 6


@dataclass(frozen=True, slots=True)
class RuleCandidate:
    """The standing rule a request qualifies for: an ``edit`` rule over ``roots`` or an ``execute`` rule named by ``key``."""

    kind: RuleKind
    label: str
    key: str = ""
    roots: tuple[str, ...] = ()

    def offer(self) -> dict[str, object]:
        """What the approval card says about the rule it would add: its kind, what it names and how long it stands."""
        return {"kind": self.kind, "label": self.label, "ttl_seconds": RULE_TTL_SECONDS}


def assess(
    request: PermissionRequest,
    *,
    workspace: str,
    roots: Sequence[str],
    security: Callable[[], SecurityConfig],
) -> RuleCandidate | None:
    """The rule ``request`` qualifies for, or ``None`` when it is to be asked every time."""
    if _asks_for_more(request.input, _SCAN_DEPTH):
        return None
    if request.kind == "edit":
        return _edit_candidate(request, workspace, roots, security)
    if request.kind == "execute":
        return _execute_candidate(request, workspace, roots)
    return None


def shown_whole(candidate: RuleCandidate, request: PermissionRequest, payload: Mapping[str, object]) -> bool:
    """Whether the approval ``payload`` showed what ``candidate`` stands for in full.

    The card cuts what it shows (and masks secrets); a rule is only offered for what the person could read whole: the
    paths of an edit, the paths and every field of a command.
    """
    if payload.get("paths") != list(request.paths):
        return False
    return candidate.kind == "edit" or payload.get("tool_input") == request.input


def _asks_for_more(value: object, depth: int) -> bool:
    """Whether a field named like an escalation holds anything; a structure nested deeper than ``depth`` is not read, so not trusted."""
    if not isinstance(value, dict | list):
        return False
    if depth == 0:
        return True
    if isinstance(value, list):
        return any(_asks_for_more(item, depth - 1) for item in value)
    return any(
        (bool(item) and _ESCALATION.search(str(key)) is not None) or _asks_for_more(item, depth - 1)
        for key, item in value.items()
    )


# -- execute ------------------------------------------------------------------------------------------------------


def _is_plain_command(command: object) -> TypeGuard[str]:
    if not isinstance(command, str) or not command or len(command) > MAX_COMMAND_CHARS:
        return False
    if not command.isascii() or _PLAIN_COMMAND.fullmatch(command) is None:
        return False
    program = command.split(" ", 1)[0]
    # A leading ``NAME=value`` is an environment change and a leading ``-`` is not a program: neither is a plain command.
    return bool(program) and "=" not in program and not program.startswith("-")


def _execute_candidate(request: PermissionRequest, workspace: str, roots: Sequence[str]) -> RuleCandidate | None:
    command = request.input.get("command")
    if not _is_plain_command(command):
        return None
    key = _execute_key(request, workspace, roots)
    return None if key is None else RuleCandidate("execute", label=command, key=key)


def _execute_key(request: PermissionRequest, workspace: str, roots: Sequence[str]) -> str | None:
    """A digest over everything the request says and where it runs, so any other request has another key.

    The whole ``input`` stands in it, whatever its fields are called: a field this code has never heard of changes the
    key and the request is asked. Where it runs (the workspace and the folders of the chat) stands in it too, so a rule
    does not follow a chat into folders it was not given for.
    """
    material = {
        "agent": request.agent,
        "tool": request.tool_name,
        "kind": request.kind,
        "input": {name: value for name, value in request.input.items() if name not in _DISPLAY_ONLY_FIELDS},
        "paths": list(request.paths),
        "workspace": workspace,
        "roots": sorted(set(roots)),
    }
    try:
        encoded = json.dumps(material, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        return None
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()


# -- edit ---------------------------------------------------------------------------------------------------------


def _edit_candidate(
    request: PermissionRequest, workspace: str, roots: Sequence[str], security: Callable[[], SecurityConfig]
) -> RuleCandidate | None:
    typed = request.paths
    if not typed or len(typed) > MAX_EDIT_PATHS or not all(path and names_host_file(path) for path in typed):
        return None
    declared = _resolved(typed, workspace)
    named = _named_files(request.input)
    if declared is None or not named:
        return None
    # The request must say the same files in its input as in its paths: a path the agent names only in one of them
    # is a file nobody judged.
    if set(_resolved(named, workspace) or ()) != set(declared):
        return None
    verdict, _ = evaluate_tool_call("file_write", {"paths": list(typed)}, security(), workspace_root=workspace)
    if verdict is not PermissionAction.ALLOW:
        return None
    covering = _covering_roots(declared, roots)
    if covering is None:
        return None
    return RuleCandidate("edit", label=", ".join(covering)[:_LABEL_CHARS], roots=covering)


def _resolved(paths: Sequence[str], workspace: str) -> tuple[str, ...] | None:
    """The file each typed path opens (every link followed), or ``None`` when one names no file."""
    opened = [opened_path(path, workspace) for path in paths]
    return None if None in opened else tuple(dict.fromkeys(path for path in opened if path is not None))


def _named_files(tool_input: Mapping[str, object]) -> list[str] | None:
    """The files the input itself names, as typed; ``None`` for a patch that deletes (or does anything but add or update)."""
    files = list(typed_file_args(dict(tool_input)))
    notebook = tool_input.get("notebook_path")
    if isinstance(notebook, str) and notebook:
        files.append(notebook)
    changes = tool_input.get("changes")
    if changes is None:
        return files
    if not isinstance(changes, list):
        return None
    for change in changes:
        path = change.get("path") if isinstance(change, dict) else None
        if not (isinstance(change, dict) and change.get("kind") in _PATCH_KINDS and isinstance(path, str) and path):
            return None
        files.append(path)
    return files


def _covering_roots(files: Sequence[str], roots: Sequence[str]) -> tuple[str, ...] | None:
    """The folders the files lie in, or ``None`` when one lies outside them all, is a file a tool runs unasked, or is in a
    folder too broad for a rule.

    A rule names the innermost folder that holds a file: the folder the person granted on its own is the root of what
    is below it. Whether the file is one a tool runs is judged against every folder that holds it, so a folder granted
    inside ``.github`` does not hide where it sits.
    """
    canonical = tuple(dict.fromkeys(os.path.realpath(root) for root in roots if root))
    covering: set[str] = set()
    for path in files:
        holding = [root for root in canonical if is_canonical_subpath(path, root)]
        if not holding or path in holding or os.path.isdir(path) or _is_guarded_file(path):
            return None
        if any(is_execution_bearing(path, root) for root in holding):
            return None
        innermost = max(holding, key=len)
        if _holds_home(innermost):
            return None
        covering.add(innermost)
    return tuple(sorted(covering))


def _is_guarded_file(path: str) -> bool:
    """A file the permission engine guards by itself: secrets, instruction files, git hooks and config, session evidence.

    The engine asks about these under its default rules, but its rules can be loosened; a standing rule never covers them.
    """
    return (
        is_sensitive_file(path)
        or is_protected_instruction_file(path)
        or is_executable_git_metadata_file(path)
        or is_evidence_readonly_file(path)
    )


def _holds_home(root: str) -> bool:
    """Whether ``root`` is the home folder or one above it: a rule over it would cover where a machine runs things from."""
    return is_canonical_subpath(os.path.realpath(os.path.expanduser("~")), root)
