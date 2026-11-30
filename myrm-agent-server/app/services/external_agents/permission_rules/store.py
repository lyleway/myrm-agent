"""The standing permission rules of chats, kept on the chat row.

[INPUT]
- app.database.repositories.chat_permission_rule_repo::ChatPermissionRuleRepository (POS: 外部 Agent 权限规则仓储)
- app.database.factory::acquire_write_lock (POS: SQLite write lock for a transaction that reads before it writes)
- app.platform_utils::get_session_factory (POS: database sessions)
- .model::MAX_RULES, PermissionRule, rule_from_json, rule_to_json (POS: 规则的值类型与存储形态)

[OUTPUT]
- PermissionRuleStore: ``live`` (the rules still standing), ``add``, ``remove``, ``clear``

[POS]
Durable home of the rules, so a restart of the server keeps what a person allowed for the next hours. Reading never
writes. Every write reads the list under the write lock first, drops what has lapsed and what the new rule replaces
(same agent and same thing allowed, so asking again only renews it), and keeps the newest ``MAX_RULES``. An entry that
does not read back whole is dropped by the next write and never covers anything before it.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from app.database.factory import acquire_write_lock
from app.database.repositories.chat_permission_rule_repo import ChatPermissionRuleRepository
from app.platform_utils import get_session_factory

from .model import MAX_RULES, PermissionRule, rule_from_json, rule_to_json


def _replaces(new: PermissionRule, old: PermissionRule) -> bool:
    if (new.agent, new.kind) != (old.agent, old.kind):
        return False
    return new.key == old.key if new.kind == "execute" else set(new.roots) == set(old.roots)


class PermissionRuleStore:
    """The rules of any chat, on its row; ``clock`` is the time rules lapse by (epoch seconds)."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock

    async def live(self, chat_id: str) -> list[PermissionRule]:
        """The rules of the chat that have not lapsed, oldest first."""
        async with get_session_factory()() as db:
            stored = await ChatPermissionRuleRepository.get(db, chat_id)
        now = self._clock()
        rules = [rule for entry in stored if (rule := rule_from_json(entry)) is not None and rule.live(now)]
        return sorted(rules, key=lambda rule: rule.created_at)

    async def add(self, chat_id: str, rule: PermissionRule) -> None:
        """Keep ``rule`` for the chat, in place of the one it renews; an incognito chat keeps nothing."""
        async with get_session_factory()() as db:
            await acquire_write_lock(db)
            now = self._clock()
            standing = [
                kept
                for entry in await ChatPermissionRuleRepository.get(db, chat_id)
                if (kept := rule_from_json(entry)) is not None and kept.live(now) and not _replaces(rule, kept)
            ]
            newest = sorted([*standing, rule], key=lambda kept: kept.created_at)[-MAX_RULES:]
            await ChatPermissionRuleRepository.put(db, chat_id, [rule_to_json(kept) for kept in newest])
            await db.commit()

    async def remove(self, chat_id: str, rule_id: str) -> None:
        """Take one rule back; an unknown id changes nothing."""
        async with get_session_factory()() as db:
            await acquire_write_lock(db)
            entries = await ChatPermissionRuleRepository.get(db, chat_id)
            kept = [entry for entry in entries if isinstance(entry, dict) and entry.get("id") != rule_id]
            if len(kept) != len(entries):
                await ChatPermissionRuleRepository.put(db, chat_id, kept)
                await db.commit()

    async def clear(self, chat_id: str) -> None:
        """Take every rule of the chat back."""
        async with get_session_factory()() as db:
            await acquire_write_lock(db)
            await ChatPermissionRuleRepository.put(db, chat_id, [])
            await db.commit()
