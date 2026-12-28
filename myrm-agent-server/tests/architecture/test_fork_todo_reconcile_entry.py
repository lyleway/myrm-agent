"""A chat's list file is realigned from one place, and only where the chat's folder changes.

[INPUT]
- app/**/*.py: every call of ``clone_messages``, ``fork_conversation`` and ``seed_todos_in_workspace``, with the file that makes it
- app/api/chats/chat/fork.py: the calls of ``isolate_forked_chat`` and ``seed_todos_in_workspace``
- app/services/chat/conversation_fork_manager.py, conversation_fork_steps.py, context_branch_fork.py: every name or import
  of the realign and of the plan file's writers

[OUTPUT]
- Fails when ``clone_messages`` is called outside the fork manager, when ``fork_conversation`` is called outside the fork
  route, when the route does not realign after ``isolate_forked_chat``, when the fork manager or the bookmark fork mentions
  the realign or a writer of the plan file, when the realign is called from a file that is not one of the registered places
  where a chat's folder changes, or when a registered place no longer calls it. It matches by name, so a call reached through
  an alias or ``getattr`` is not seen.

[POS]
tests/architecture/test_fork_todo_reconcile_entry.py - a fork that copies messages must realign its plan file after its copies
are cut, because the file lives under the workspace the fork ends up in; a folder that a chat gains or loses is the only other
reason to realign. Each check runs on the real sources and, in the self-checks, on synthetic sources that must fail, so a check
that matches nothing cannot pass by accident.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator
from pathlib import Path

_SERVER_ROOT = Path(__file__).resolve().parents[2]
_APP = _SERVER_ROOT / "app"
_FORK_ROUTE = "app/api/chats/chat/fork.py"
_FORK_MANAGER = "app/services/chat/conversation_fork_manager.py"
_NO_REALIGN_IN = (
    _FORK_MANAGER,
    "app/services/chat/conversation_fork_steps.py",
    "app/services/chat/context_branch_fork.py",
)
_REALIGN = "seed_todos_in_workspace"
# The places where a chat's folder changes: a fork's route, a live copy cut or removed. A kept sandbox is never moved from
# under its chats, so a permanent deletion does not change any chat's folder.
_FOLDER_CHANGE_SITES = frozenset(
    {
        _FORK_ROUTE,
        "app/services/workspace/session_worktree/isolate.py",
        "app/services/workspace/session_worktree/remove.py",
    }
)
_REALIGN_NAMES = frozenset(
    {
        _REALIGN,
        "sync_workspace_todos_for_active_branch",
        "write_todos_sync_to_workspace",
        "delete_todos_sync_from_workspace",
    }
)


def _called_name(node: ast.Call) -> str | None:
    func = node.func
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None


def call_lines(source: str, name: str) -> list[int]:
    return sorted(
        node.lineno for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Call) and _called_name(node) == name
    )


def name_lines(source: str, names: frozenset[str]) -> list[int]:
    """Line of each name, attribute or import alias that is one of ``names``."""
    lines: list[int] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Name):
            mentioned = node.id
        elif isinstance(node, ast.Attribute):
            mentioned = node.attr
        elif isinstance(node, ast.alias):
            mentioned = node.name
        else:
            continue
        if mentioned in names:
            lines.append(node.lineno)
    return sorted(lines)


def callers_outside(sources: Iterable[tuple[str, str]], name: str, allowed: frozenset[str]) -> list[str]:
    return [f"{path}:{line}" for path, source in sources if path not in allowed for line in call_lines(source, name)]


def realign_follows_isolation(route_source: str) -> bool:
    """True when the route calls the realign at least once and every call comes after every isolation call."""
    isolations = call_lines(route_source, "isolate_forked_chat")
    realigns = call_lines(route_source, _REALIGN)
    return bool(isolations) and bool(realigns) and min(realigns) > max(isolations)


def _sources() -> Iterator[tuple[str, str]]:
    for path in sorted(_APP.rglob("*.py")):
        yield path.relative_to(_SERVER_ROOT).as_posix(), path.read_text(encoding="utf-8")


def _real_source(relative: str) -> str:
    return (_SERVER_ROOT / relative).read_text(encoding="utf-8")


def test_the_detectors_see_calls_mentions_and_the_settled_order() -> None:
    source = (
        "from manager import sync_workspace_todos_for_active_branch as sync\n"
        "import manager\n"
        "async def route():\n"
        "    await manager.isolate_forked_chat('a')\n"
        "    await seed_todos_in_workspace('b')\n"
    )

    assert call_lines(source, "isolate_forked_chat") == [4]
    assert name_lines(source, _REALIGN_NAMES) == [1, 5]
    assert realign_follows_isolation(source)


def test_the_fork_route_realigns_the_plan_file_after_the_isolation() -> None:
    assert realign_follows_isolation(_real_source(_FORK_ROUTE))


def test_clone_messages_is_called_only_by_the_fork_manager() -> None:
    offenders = callers_outside(_sources(), "clone_messages", frozenset({_FORK_MANAGER}))

    assert not offenders, "copy messages only in the fork manager:\n" + "\n".join(offenders)


def test_fork_conversation_is_called_only_by_the_fork_route() -> None:
    offenders = callers_outside(_sources(), "fork_conversation", frozenset({_FORK_ROUTE}))

    assert not offenders, "fork only through the fork route:\n" + "\n".join(offenders)


def test_the_fork_manager_and_the_bookmark_fork_do_not_realign_the_plan_file() -> None:
    offenders = [f"{path}:{line}" for path in _NO_REALIGN_IN for line in name_lines(_real_source(path), _REALIGN_NAMES)]

    assert not offenders, "the realign belongs to the fork route, after the isolation:\n" + "\n".join(offenders)


def test_the_realign_is_called_only_where_a_chats_folder_changes() -> None:
    offenders = callers_outside(_sources(), _REALIGN, _FOLDER_CHANGE_SITES)

    assert not offenders, "realign a chat's list only at the places where its folder changes:\n" + "\n".join(offenders)


def test_every_registered_folder_change_site_really_realigns() -> None:
    missing = [site for site in sorted(_FOLDER_CHANGE_SITES) if not call_lines(_real_source(site), _REALIGN)]

    assert not missing, "a registered site no longer realigns the list, so the registry is stale:\n" + "\n".join(missing)


def test_the_order_check_refuses_a_realign_before_the_isolation() -> None:
    realign_first = (
        "async def route():\n    await seed_todos_in_workspace('child')\n    await isolate_forked_chat('parent', 'child')\n"
    )

    assert not realign_follows_isolation(realign_first)
    assert not realign_follows_isolation("async def route():\n    await isolate_forked_chat('parent', 'child')\n")


def test_the_callers_check_refuses_a_copy_of_messages_outside_the_manager() -> None:
    synthetic = [("app/services/other.py", "def copy(parent):\n    return clone_messages(parent, 'child')\n")]

    assert callers_outside(synthetic, "clone_messages", frozenset({_FORK_MANAGER})) == ["app/services/other.py:2"]
    assert callers_outside(synthetic, "clone_messages", frozenset({"app/services/other.py"})) == []


def test_the_callers_check_refuses_a_realign_outside_the_registered_sites() -> None:
    synthetic = [("app/services/other.py", "async def drift():\n    await seed_todos_in_workspace('c')\n")]

    assert callers_outside(synthetic, _REALIGN, _FOLDER_CHANGE_SITES) == ["app/services/other.py:2"]
    assert callers_outside(synthetic, _REALIGN, frozenset({"app/services/other.py"})) == []


def test_the_mentions_check_refuses_a_realign_in_the_manager() -> None:
    synthetic = "from chat_todo_sync import sync_workspace_todos_for_active_branch\n"

    assert name_lines(synthetic, _REALIGN_NAMES) == [1]
