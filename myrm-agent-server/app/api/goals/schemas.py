"""Request and response bodies of the goal HTTP API.

[INPUT]
- pydantic::BaseModel (POS: request/response validation)
- app.services.agent.goals.goal_controls::GoalControl (POS: the controls a status request can ask for)

[OUTPUT]
- GoalStatusUpdateRequest, GoalDraftRequest, GoalDraftResponse, GoalBudgetUpdateRequest, SubgoalAddRequest: bodies of the goal status, draft, budget and subgoal endpoints

[POS]
Wire shapes of the goal routes, kept apart so the endpoint modules hold only behaviour. A request that changes a
goal carries `goal_id`: the goal the client was showing when the user acted.
"""

from pydantic import BaseModel

from app.services.agent.goals.goal_controls import GoalControl


class GoalStatusUpdateRequest(BaseModel):
    action: GoalControl
    goal_id: str
    note: str | None = None
    wait_reason: str | None = None


class GoalDraftRequest(BaseModel):
    objective: str
    locale: str | None = None


class GoalDraftResponse(BaseModel):
    constraints: list[str]
    acceptance_criteria: list[dict[str, object]]
    ui_summary: str


class GoalBudgetUpdateRequest(BaseModel):
    goal_id: str
    additional_tokens: int


class SubgoalAddRequest(BaseModel):
    goal_id: str
    text: str
