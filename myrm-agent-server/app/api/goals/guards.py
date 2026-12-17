"""Guards of the goal control routes: the goal a request names, and the refusals a control can end in.

[INPUT]
- app.core.utils.session_id::is_safe_session_id (POS: an id taken from a body or query reaches a storage key only after this check)
- myrm_agent_harness.agent.goals.protocols::GoalProvider (POS: goal lookup by id)

[OUTPUT]
- STATE_CONFLICT_CODE, BUSY_CODE, NOT_FOUND_CODE: `detail.code` of the refusals a client tells apart, mirrored by shared/config/goal_controls.json for the web client
- load_named_goal: the goal a request names; 404 `goal_not_found` for one that does not exist, is another session's, or has an unsafe id
- require_open_goal: 409 for a goal that already finished
- state_conflict, goal_busy: the two 409 refusals
- goal_write_errors: maps what a goal write raises to a 409 (the goal changed under the write) or a logged 500
- control_lock: serialises the goal-changing requests of one session

[POS]
A control is made for the goal its card shows, not for whichever goal the session has by the time the request
arrives, so every request names that goal (`goal_id`). A goal that is gone, replaced, finished or in a status the
control does not start from is an explicit 409 the client can tell apart from a failure, never a write to another goal.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING
from weakref import WeakValueDictionary

from fastapi import HTTPException

from app.core.utils.session_id import is_safe_session_id

if TYPE_CHECKING:
    from myrm_agent_harness.agent.goals.protocols import GoalProvider
    from myrm_agent_harness.agent.goals.types import Goal

logger = logging.getLogger(__name__)

STATE_CONFLICT_CODE = "goal_state_conflict"
BUSY_CODE = "goal_busy"
NOT_FOUND_CODE = "goal_not_found"

_SESSION_LOCKS: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


def state_conflict(message: str) -> HTTPException:
    """409: the goal is not in a state the request fits (replaced, finished, or moved on); the client should re-read it."""
    return HTTPException(status_code=409, detail={"code": STATE_CONFLICT_CODE, "message": message})


def goal_busy(message: str) -> HTTPException:
    """409: the request fits the goal but the session cannot take it yet; the same request works shortly."""
    return HTTPException(status_code=409, detail={"code": BUSY_CODE, "message": message})


async def load_named_goal(provider: GoalProvider, session_id: str, goal_id: str) -> Goal:
    """The goal `goal_id` of this session; an unknown id, another session's goal and an unsafe id are all a 404."""
    goal = await provider.get_goal(goal_id) if is_safe_session_id(goal_id) else None
    if goal is None or goal.session_id != session_id:
        raise HTTPException(status_code=404, detail={"code": NOT_FOUND_CODE, "message": "Goal not found"})
    return goal


def require_open_goal(goal: Goal) -> None:
    """Budget and subgoals only matter to a goal that can still run; a finished one is a state conflict."""
    if goal.is_terminal:
        raise state_conflict(f"Goal is {goal.status.value}")


@contextmanager
def goal_write_errors(failure: str) -> Iterator[None]:
    """Answer what a goal write raises: the goal's kernel refuses a goal that changed under the write.

    `ValueError` (goal gone, goal finished, status not fit) and `IndexError` (subgoal gone) both mean the goal is
    no longer what the request was made for, so they are a 409; anything else is an internal error, logged with
    its traceback and answered with `failure`.
    """
    try:
        yield
    except HTTPException:
        raise
    except (ValueError, IndexError) as exc:
        raise state_conflict(str(exc)) from exc
    except Exception as exc:
        logger.exception(failure)
        raise HTTPException(status_code=500, detail=failure) from exc


def control_lock(session_id: str) -> asyncio.Lock:
    """The session's lock, held across a request's check and write so two requests cannot both pass the check.

    A lock lives only while a request holds or waits on it, so idle sessions cost nothing. It orders the HTTP
    requests of this process; a turn the agent is running writes the goal on its own and is not blocked by it.
    """
    lock = _SESSION_LOCKS.get(session_id)
    if lock is None:
        lock = _SESSION_LOCKS[session_id] = asyncio.Lock()
    return lock
