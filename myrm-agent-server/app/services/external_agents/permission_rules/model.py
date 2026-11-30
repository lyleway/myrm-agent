"""A standing answer to an external agent's permission requests: what a rule is, how long it stands, how it is stored.

[INPUT]
- (none: standard library only)

[OUTPUT]
- RuleKind: what a rule answers: ``edit`` (files inside folders) or ``execute`` (one exact command)
- PermissionRule: one standing answer of one chat, for one agent
- RULE_TTL_SECONDS, MAX_RULES: how long a rule stands and how many a chat keeps
- rule_to_json, rule_from_json: the stored form; an entry that does not read back whole parses to ``None``

[POS]
The value type of the rules layer. A rule is data, never behaviour: whether a request is covered is decided by
``candidate`` from the raw request, and the rule only says which candidates the person already said yes to.
A stored entry that is malformed, whatever the cause, covers nothing: a rule widens what runs unasked, so a rule that
cannot be read in full is never guessed at.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Final, Literal, TypeGuard

RuleKind = Literal["edit", "execute"]

# A rule is a convenience for one working session, not a policy: it lapses, so a forgotten one stops covering anything.
RULE_TTL_SECONDS: Final = 8 * 60 * 60
# More than a person reads: a chat that keeps asking for new rules is better served by asking.
MAX_RULES: Final = 50

_KEY = re.compile(r"[0-9a-f]{64}")


def _is_kind(value: object) -> TypeGuard[RuleKind]:
    return value == "edit" or value == "execute"


def _is_time(value: object) -> TypeGuard[int | float]:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


@dataclass(frozen=True, slots=True)
class PermissionRule:
    """One standing answer: ``agent`` may do what ``kind`` says, in this chat, until ``expires_at`` (epoch seconds).

    An ``execute`` rule is one request, named by ``key`` (a digest over everything that request said); an ``edit`` rule
    is a set of folders (``roots``, canonical paths), and covers files inside them. ``label`` is only what the person
    reads in the list of rules.
    """

    id: str
    agent: str
    kind: RuleKind
    label: str
    created_at: float
    expires_at: float
    key: str = ""
    roots: tuple[str, ...] = ()

    def live(self, now: float) -> bool:
        return now < self.expires_at


def rule_to_json(rule: PermissionRule) -> dict[str, object]:
    return {
        "id": rule.id,
        "agent": rule.agent,
        "kind": rule.kind,
        "label": rule.label,
        "created_at": rule.created_at,
        "expires_at": rule.expires_at,
        "key": rule.key,
        "roots": list(rule.roots),
    }


def rule_from_json(raw: object) -> PermissionRule | None:
    """The rule a stored entry holds, or ``None`` when any part of it is missing, mistyped or empty."""
    if not isinstance(raw, dict):
        return None
    rule_id, agent, kind, label = raw.get("id"), raw.get("agent"), raw.get("kind"), raw.get("label")
    created_at, expires_at, key, roots = raw.get("created_at"), raw.get("expires_at"), raw.get("key"), raw.get("roots")
    if not (isinstance(rule_id, str) and rule_id and isinstance(agent, str) and agent and isinstance(label, str)):
        return None
    if not (_is_kind(kind) and _is_time(created_at) and _is_time(expires_at) and isinstance(key, str)):
        return None
    if not (isinstance(roots, list) and all(isinstance(root, str) and root for root in roots)):
        return None
    if kind == "execute" and (not _KEY.fullmatch(key) or roots):
        return None
    if kind == "edit" and (key or not roots):
        return None
    return PermissionRule(rule_id, agent, kind, label, float(created_at), float(expires_at), key, tuple(roots))
