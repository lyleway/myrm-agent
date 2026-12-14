"""Contract: shared/config/goal_controls.json states exactly which controls each goal status takes.

The web client reads the same JSON to decide which controls a goal card offers, so this test is what keeps that file
honest. Every (control, status) pair is run through the real `POST /goals/{session_id}/status` against a goal forced
into the status: a pair the file lists under `from` is applied, one that already sits at `to` succeeds without a
write, every other pair is a 409 that changes nothing.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from myrm_agent_harness.agent.goals.types import GoalStatus

from app.api.goals import guards
from app.services.agent.goals.goal_controls import CONTROL_RULES, GoalControl
from app.services.agent.goals.goal_registry import GoalRegistry
from tests.api.goals.conftest import ControlCall

_CONTRACT = json.loads(
    (Path(__file__).resolve().parents[4] / "shared" / "config" / "goal_controls.json").read_text(encoding="utf-8")
)
_CONTROLS: dict[str, dict[str, object]] = _CONTRACT["controls"]
_ALL_STATUSES = [status.value for status in GoalStatus]


def test_shared_contract_names_every_control_with_known_statuses() -> None:
    assert sorted(_CONTROLS) == sorted(control.value for control in GoalControl)
    for name, rule in _CONTROLS.items():
        sources = rule["from"]
        assert isinstance(sources, list)
        assert len(sources) == len(set(sources)), f"{name} lists a source status twice"
        assert set(sources) | {rule["to"]} <= set(_ALL_STATUSES), f"{name} names an unknown status"


def test_server_rule_table_is_the_shared_contract() -> None:
    server = {
        control.value: {"to": rule.to.value, "from": sorted(status.value for status in rule.sources)}
        for control, rule in CONTROL_RULES.items()
    }
    shared = {name: {"to": rule["to"], "from": sorted(rule["from"])} for name, rule in _CONTROLS.items()}

    assert server == shared


def test_refusal_codes_are_the_ones_the_routes_answer_with() -> None:
    assert _CONTRACT["refusal_codes"] == {
        "state_conflict": guards.STATE_CONFLICT_CODE,
        "busy": guards.BUSY_CODE,
        "not_found": guards.NOT_FOUND_CODE,
    }


@pytest.mark.parametrize("status", _ALL_STATUSES)
@pytest.mark.parametrize("action", sorted(_CONTROLS))
async def test_the_route_follows_the_contract_for_every_control_and_status(
    control: ControlCall, action: str, status: str
) -> None:
    session_id = f"goal-contract-{uuid.uuid4().hex[:8]}"
    provider = GoalRegistry.register(session_id)
    goal = await provider.create_goal(session_id, "Ship the report")
    await provider.update_status(goal.goal_id, GoalStatus(status))
    before = await provider.get_goal(goal.goal_id)
    assert before is not None

    response = control(session_id, goal.goal_id, action)

    after = await provider.get_goal(goal.goal_id)
    assert after is not None
    rule = _CONTROLS[action]
    if status in rule["from"]:
        assert response.status_code == 200, response.text
        assert response.json() == {"status": "success", "goal_id": goal.goal_id, "new_status": rule["to"]}
        assert after.status.value == rule["to"]
    elif status == rule["to"]:
        assert response.status_code == 200, response.text
        assert response.json()["new_status"] == status
        assert after.updated_at == before.updated_at, "a goal already where the control leads is not written"
    else:
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == _CONTRACT["refusal_codes"]["state_conflict"]
        assert after.status.value == status
        assert after.updated_at == before.updated_at, "a refused control changes nothing"
