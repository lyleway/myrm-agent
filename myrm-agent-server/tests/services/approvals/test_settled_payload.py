"""What the payload of an external agent's permission request holds once a person has decided it, without a database."""

from __future__ import annotations

from app.services.approvals.external_agent_permission import (
    DECISION_NOTE_CHARS,
    DECISION_NOTE_KEY,
    RULE_GRANTED_KEY,
    RULE_OFFER_KEY,
    settled_payload,
)

_OFFERED: dict[str, object] = {"command": "ls", RULE_OFFER_KEY: {"kind": "execute", "label": "ls"}}


def test_edits_replace_the_ordinary_fields_and_leave_the_original_alone() -> None:
    original: dict[str, object] = {"command": "ls", "cwd": "/work"}

    settled = settled_payload(original, {"command": "ls -la"}, comment=None, grant=False)

    assert settled == {"command": "ls -la", "cwd": "/work"}
    assert original == {"command": "ls", "cwd": "/work"}


def test_neither_the_offer_nor_the_grant_can_be_written_by_an_edit() -> None:
    edits: dict[str, object] = {RULE_OFFER_KEY: {"kind": "edit", "label": "/"}, RULE_GRANTED_KEY: True}

    assert settled_payload(_OFFERED, edits, comment=None, grant=False) == _OFFERED


def test_the_grant_lands_only_where_an_offer_was_made_and_the_person_took_it() -> None:
    assert settled_payload(_OFFERED, None, comment=None, grant=True)[RULE_GRANTED_KEY] is True
    assert RULE_GRANTED_KEY not in settled_payload(_OFFERED, None, comment=None, grant=False)
    assert RULE_GRANTED_KEY not in settled_payload({"command": "ls"}, None, comment=None, grant=True)


def test_an_edit_cannot_plant_an_offer_for_the_grant_to_take() -> None:
    planted: dict[str, object] = {RULE_OFFER_KEY: {"kind": "execute", "label": "rm -rf /"}}

    settled = settled_payload({"command": "ls"}, planted, comment=None, grant=True)

    assert RULE_OFFER_KEY not in settled
    assert RULE_GRANTED_KEY not in settled


def test_the_reason_is_trimmed_bounded_and_kept_only_when_there_is_one() -> None:
    assert settled_payload({}, None, comment="  Use /tmp  ", grant=False) == {DECISION_NOTE_KEY: "Use /tmp"}
    assert settled_payload({}, None, comment="   ", grant=False) == {}
    assert settled_payload({}, None, comment=None, grant=False) == {}

    long_reason = settled_payload({}, None, comment="x" * (DECISION_NOTE_CHARS + 50), grant=False)[DECISION_NOTE_KEY]

    assert isinstance(long_reason, str)
    assert len(long_reason) == DECISION_NOTE_CHARS
