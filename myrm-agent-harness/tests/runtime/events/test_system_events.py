"""Every system event DTO that offers ``to_dict`` can build its payload.

A ``to_dict`` that reads an attribute its class does not have fails only when it is first
called, which may be never. So each DTO that offers one has to prove it with a working sample.
"""

from __future__ import annotations

import json
from pathlib import PurePosixPath
from typing import Protocol

import pytest

from myrm_agent_harness.runtime.events import system_events
from myrm_agent_harness.runtime.events.system_events import (
    DelegationPolicyDecision,
    JsonObject,
    MCPAuthExpiredEvent,
    SubagentLifecycleData,
    to_json_object,
)


class _HasToDict(Protocol):
    def to_dict(self) -> JsonObject: ...


_POLICY = DelegationPolicyDecision(
    allowed=False,
    reason="depth exhausted",
    requested_role="worker",
    effective_scope="none",
)

# One working sample per DTO that defines ``to_dict``; the lifecycle data carries a policy so
# that the nested payload is built too.
_SAMPLES: dict[str, _HasToDict] = {
    "DelegationPolicyDecision": _POLICY,
    "SubagentLifecycleData": SubagentLifecycleData(agent_type="research", status="denied", policy=_POLICY),
    "MCPAuthExpiredEvent": MCPAuthExpiredEvent(server_name="天气", error_detail="401 Unauthorized"),
}


def _dtos_with_to_dict() -> set[str]:
    return {
        name
        for name, obj in vars(system_events).items()
        if isinstance(obj, type) and obj.__module__ == system_events.__name__ and "to_dict" in vars(obj)
    }


def test_every_dto_that_defines_to_dict_has_a_sample_here() -> None:
    assert _dtos_with_to_dict() == set(_SAMPLES)


@pytest.mark.parametrize("name", sorted(_SAMPLES))
def test_the_payload_of_a_sample_is_json(name: str) -> None:
    payload = _SAMPLES[name].to_dict()

    assert json.loads(json.dumps(payload, allow_nan=False)) == payload


class TestToJsonObject:
    """Event data of any shape becomes a payload that ``json.dumps`` accepts."""

    def test_no_data_is_an_empty_payload(self) -> None:
        assert to_json_object(None) == {}

    def test_json_scalars_pass_through_unchanged(self) -> None:
        data = {"text": "a", "count": 3, "ratio": 0.5, "flag": False, "nothing": None}

        assert to_json_object(data) == data

    def test_mappings_and_collections_are_converted_all_the_way_down_with_string_keys(self) -> None:
        payload = to_json_object({"outer": {1: (1, 2), "set": {7}, "frozen": frozenset({8})}, "items": [{"k": None}]})

        assert payload == {"outer": {"1": [1, 2], "set": [7], "frozen": [8]}, "items": [{"k": None}]}

    def test_a_value_json_cannot_hold_becomes_its_text(self) -> None:
        payload = to_json_object({"path": PurePosixPath("a/b"), "raw": b"x"})

        assert payload == {"path": "a/b", "raw": "b'x'"}
        assert json.loads(json.dumps(payload, allow_nan=False)) == payload
