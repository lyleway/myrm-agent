"""Permission requests of external agents, and a workspace they ask about, for the standing-rule tests.

[INPUT]
- myrm_agent_harness.toolkits.acp.types::PermissionRequest (POS: 外部 Agent 委托协议：权限请求)

[OUTPUT]
- command_request: an ``execute`` request as Claude Code's Bash tool sends it
- edit_request: an ``edit`` request over files, as the agent's file tools send it
- Tree / make_tree: a workspace with source, a hook folder, workflow files and a link out of it, beside a folder nobody granted
- MemoryRuleStore: the rules of a chat held in memory, which can be made to fail

[POS]
The requests are shaped like the ones the drivers hand the broker (raw ``input`` as the agent sent it, ``paths`` as typed), so
a test of the rules layer judges what production judges.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path

from myrm_agent_harness.toolkits.acp.types import PermissionRequest

from app.services.external_agents.permission_rules import PermissionRule, PermissionRuleStore


def command_request(
    command: str = "make test",
    *,
    agent: str = "claude",
    paths: tuple[str, ...] = (),
    tool_name: str = "Bash",
    **fields: object,
) -> PermissionRequest:
    return PermissionRequest(
        agent=agent,
        session_id=f"{agent}-chat-1",
        tool_name=tool_name,
        kind="execute",
        title=f"Run: {command}"[:300],
        input={"command": command, **fields},
        paths=paths,
        tool_call_id="call-1",
    )


def edit_request(
    *files: str | Path,
    agent: str = "claude",
    kind: str = "edit",
    input: dict[str, object] | None = None,
) -> PermissionRequest:
    paths = tuple(str(file) for file in files)
    default_input: dict[str, object] = {"file_path": paths[0]} if len(paths) == 1 else {"paths": list(paths)}
    return PermissionRequest(
        agent=agent,
        session_id=f"{agent}-chat-1",
        tool_name="Edit",
        kind=kind,
        title=f"Edit: {paths[0]}",
        input=default_input if input is None else input,
        paths=paths,
        tool_call_id="call-2",
    )


@dataclass(frozen=True, slots=True)
class Tree:
    """A workspace and a folder beside it that no chat granted; every path in ``workspace`` is a canonical one."""

    workspace: Path
    outside: Path

    def path(self, relative: str) -> str:
        return str(self.workspace / relative)


def make_tree(base: Path) -> Tree:
    workspace = (base / "ws").resolve()
    outside = (base / "outside").resolve()
    for folder in ("src", ".github/workflows", ".git/hooks"):
        (workspace / folder).mkdir(parents=True)
    outside.mkdir()
    (workspace / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (workspace / "README.md").write_text("# readme\n", encoding="utf-8")
    os.symlink(outside, workspace / "link")
    return Tree(workspace, outside)


class MemoryRuleStore(PermissionRuleStore):
    """The rules of every chat in one list; ``failing`` (``"live"`` or ``"add"``) makes that operation raise."""

    def __init__(self) -> None:
        super().__init__()
        self.rules: list[PermissionRule] = []
        self.failing: str | None = None

    async def live(self, chat_id: str) -> list[PermissionRule]:
        if self.failing == "live":
            raise RuntimeError("database is locked")
        return [rule for rule in self.rules if rule.live(time.time())]

    async def add(self, chat_id: str, rule: PermissionRule) -> None:
        if self.failing == "add":
            raise RuntimeError("database is locked")
        self.rules.append(rule)
