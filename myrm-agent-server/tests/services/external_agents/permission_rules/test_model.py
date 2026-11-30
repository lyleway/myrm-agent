"""A stored rule reads back whole or not at all: an entry that is in any way malformed covers nothing."""

from __future__ import annotations

import json
import math
from dataclasses import replace

import pytest

from app.services.external_agents.permission_rules.model import (
    MAX_RULES,
    RULE_TTL_SECONDS,
    PermissionRule,
    rule_from_json,
    rule_to_json,
)

_KEY = "a" * 64


def _execute_rule(**changes: object) -> PermissionRule:
    rule = PermissionRule("r1", "claude", "execute", "make test", 1_000.0, 1_000.0 + RULE_TTL_SECONDS, key=_KEY)
    return replace(rule, **changes)


def _edit_rule(**changes: object) -> PermissionRule:
    rule = PermissionRule("r2", "codex", "edit", "/work/repo", 1_000.0, 2_000.0, roots=("/work/repo",))
    return replace(rule, **changes)


def test_a_rule_stands_until_its_expiry_and_not_a_moment_longer() -> None:
    rule = _execute_rule(expires_at=2_000.0)

    assert rule.live(1_999.9)
    assert not rule.live(2_000.0)
    assert not rule.live(9_999.0)


@pytest.mark.parametrize(
    "rule", [_execute_rule(), _edit_rule(), _edit_rule(roots=("/a", "/b"))], ids=["execute", "edit", "edit-two"]
)
def test_a_rule_reads_back_as_it_was_stored(rule: PermissionRule) -> None:
    stored = json.loads(json.dumps(rule_to_json(rule)))

    assert rule_from_json(stored) == rule


def test_a_chat_keeps_few_rules_and_they_do_not_last_the_day() -> None:
    assert MAX_RULES == 50
    assert RULE_TTL_SECONDS == 8 * 60 * 60


def _stored(**changes: object) -> dict[str, object]:
    return {**rule_to_json(_execute_rule()), **changes}


def _stored_edit(**changes: object) -> dict[str, object]:
    return {**rule_to_json(_edit_rule()), **changes}


_MALFORMED = {
    "not a dict": None,
    "a list": ["id"],
    "a string": "rule",
    "no id": _stored(id=None),
    "empty id": _stored(id=""),
    "numeric id": _stored(id=7),
    "no agent": _stored(agent=""),
    "no label": _stored(label=None),
    "unknown kind": _stored(kind="delete"),
    "no kind": _stored(kind=None),
    "created_at text": _stored(created_at="1000"),
    "created_at bool": _stored(created_at=True),
    "expires_at nan": _stored(expires_at=math.nan),
    "expires_at inf": _stored(expires_at=math.inf),
    "expires_at missing": {k: v for k, v in _stored().items() if k != "expires_at"},
    "key not text": _stored(key=7),
    "execute key too short": _stored(key="a" * 63),
    "execute key upper case": _stored(key="A" * 64),
    "execute key not hex": _stored(key="g" * 64),
    "execute with roots": _stored(roots=["/work"]),
    "edit with a key": _stored_edit(key=_KEY),
    "edit without roots": _stored_edit(roots=[]),
    "edit roots not a list": _stored_edit(roots="/work/repo"),
    "edit root empty": _stored_edit(roots=[""]),
    "edit root not text": _stored_edit(roots=[3]),
}


@pytest.mark.parametrize("raw", list(_MALFORMED.values()), ids=list(_MALFORMED))
def test_an_entry_that_is_malformed_in_any_way_covers_nothing(raw: object) -> None:
    assert rule_from_json(raw) is None


def test_numbers_that_json_wrote_as_integers_are_times_like_any_other() -> None:
    rule = rule_from_json(_stored(created_at=1_000, expires_at=2_000))

    assert rule is not None
    assert (rule.created_at, rule.expires_at) == (1_000.0, 2_000.0)
