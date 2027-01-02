"""The host side of an external agent's permission requests: a person decides, through the approval pipeline.

[INPUT]
- myrm_agent_harness.toolkits.acp.types::PermissionRequest, PermissionVerdict (POS: 外部 Agent 委托协议：权限请求与裁决)
- myrm_agent_harness.api::escape_invisible_unicode, redact_field_text, redact_nested (POS: 展示给人的参数先转义不可见字符再脱敏)
- app.services.approvals.registry::ApprovalRegistry (POS: 统一审批注册与唤醒中枢)
- app.services.approvals.external_agent_permission::ACTION_TYPE, NO_ANSWER_MESSAGE, RULE_OFFER_KEY, TASK_RUN_INACTIVE_MESSAGE, note_of, pending_permission_answers, rule_granted, verdict_of (POS: 审批决定交还给等待它的回合，及其常驻规则的提议与授予)
- app.services.approvals.task_approval::bind_task_approval (POS: 任务权限审批的任务/运行/原请求绑定)
- .permission_rules::ChatPermissionRules, shown_whole (POS: 一个聊天的常驻规则，及一个请求是否整体展示给了人)

[OUTPUT]
- ChatPermissionBroker: the ``PermissionBroker`` of one chat's, or one task's, delegated turns
- permission_payload: the approval payload of one request, redacted and bounded

[POS]
Each permission request of a delegated turn becomes an ``external_agent_permission`` approval of the chat (or of the
kanban task, which has no chat to say what the agent is working on, so the approval names it as its ``subject``), shown
on every surface the approval pipeline reaches (WebUI, IM card), and the turn waits for the person's answer. The turn's own time
limit stands still meanwhile (the harness pauses it); how long a person may take is this broker's rule: an unanswered
request is refused after ``DECISION_TTL_SECONDS``. A request whose turn ends first is withdrawn, so no card outlives it.
Everything shown to the person is redacted and bounded: the payload is stored and pushed to every surface.
A chat's broker also holds that chat's standing rules (``permission_rules``): they answer before anyone is asked, and a
request they could cover says so in its payload (``rule_offer``) when the person is shown all of it. The rules are judged
from the raw request, never from the bounded payload; the person's grant is read back from the decided approval.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from myrm_agent_harness.api import escape_invisible_unicode, redact_field_text, redact_nested
from myrm_agent_harness.toolkits.acp.types import PermissionVerdict

from app.services.approvals.external_agent_permission import (
    ACTION_TYPE,
    NO_ANSWER_MESSAGE,
    RULE_OFFER_KEY,
    TASK_RUN_INACTIVE_MESSAGE,
    note_of,
    pending_permission_answers,
    rule_granted,
    verdict_of,
)
from app.services.approvals.registry import ApprovalRegistry
from app.services.approvals.task_approval import bind_task_approval

from .permission_rules import shown_whole

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.acp.types import PermissionRequest

    from app.database.models.approval import ApprovalRecord
    from app.services.approvals.external_agent_permission import PendingPermissionAnswers

    from .permission_rules import ChatPermissionRules

logger = logging.getLogger(__name__)

DECISION_TTL_SECONDS = 600

# Requests that run commands or remove things are what a batch approval must not wave through unconfirmed.
_HIGH_RISK_KINDS = frozenset({"execute", "delete", "move"})

# Shown values are redacted over a window that holds any secret the shown part could start, then cut to what a card shows.
_SCAN_CHARS = 20_000
_SHOWN_CHARS = 2_000
_SHOWN_PATHS = 20
_SHOWN_PATH_CHARS = 500
_SHOWN_SUBJECT_CHARS = 200


def _shown(text: str, limit: int = _SHOWN_CHARS) -> str:
    text = escape_invisible_unicode(text[:_SCAN_CHARS])
    redacted = redact_field_text("", text)
    return redacted if len(redacted) <= limit else f"{redacted[:limit]}…"


def _shown_leaf(key: str, text: str) -> str:
    redacted = redact_field_text(key, escape_invisible_unicode(text[:_SCAN_CHARS]))
    return redacted if len(redacted) <= _SHOWN_CHARS else f"{redacted[:_SHOWN_CHARS]}…"


def permission_payload(request: PermissionRequest, workspace: str, subject: str | None = None) -> dict[str, object]:
    """The approval payload of ``request``: what the person is asked to allow, redacted and bounded.

    ``subject`` is what the agent is working on, for a turn nobody is watching (a kanban task's title).
    """
    tool_input = redact_nested(dict(request.input), _shown_leaf)
    payload: dict[str, object] = {
        "action_type": ACTION_TYPE,
        "agent": request.agent,
        "tool_name": request.tool_name,
        "kind": request.kind,
        "title": _shown(request.title, 300),
        "tool_input": tool_input if isinstance(tool_input, dict) else {},
        "paths": [_shown(path, _SHOWN_PATH_CHARS) for path in request.paths[:_SHOWN_PATHS]],
        "workspace": workspace,
        "session_id": request.session_id,
    }
    if subject:
        payload["subject"] = _shown(subject, _SHOWN_SUBJECT_CHARS)
    command = request.input.get("command")
    if isinstance(command, str):
        # The batch risk classifier and the card both read the command from the top level of the payload.
        payload["command"] = _shown(command)
    return payload


@dataclass(frozen=True, slots=True)
class ChatPermissionBroker:
    """The ``PermissionBroker`` of one chat: a request becomes an approval, and the turn waits for its decision.

    ``rules`` are the standing answers the person gave in this chat; they answer before anyone is asked, and a request
    they could cover offers the person to add one. Only a chat's own turns get them: a task nobody watches never does.
    """

    agent_id: str
    chat_id: str | None
    workspace: str
    answers: PendingPermissionAnswers = pending_permission_answers
    ttl_seconds: float = DECISION_TTL_SECONDS
    subject: str | None = None
    rules: ChatPermissionRules | None = None
    task_id: str | None = None
    task_run_id: str | None = None

    async def decide(self, request: PermissionRequest) -> PermissionVerdict:
        rules = self.rules
        candidate = rules.assess(request) if rules is not None else None
        if rules is not None and candidate is not None and await rules.permits(request.agent, candidate):
            logger.info(
                "external_agent_permission_standing_allow agent=%s kind=%s chat=%s", request.agent, request.kind, self.chat_id
            )
            return PermissionVerdict(allowed=True)
        payload = permission_payload(request, self.workspace, self.subject)
        # A rule is offered only for what the person is shown whole: a cut or redacted request is allowed once or not at all.
        offer = candidate if candidate is not None and shown_whole(candidate, request, payload) else None
        if offer is not None:
            payload[RULE_OFFER_KEY] = offer.offer()
        if self.task_id is not None:
            payload = bind_task_approval(payload, task_id=self.task_id, run_id=self.task_run_id)
        record = await ApprovalRegistry.create_approval(
            agent_id=self.agent_id,
            action_type=ACTION_TYPE,
            payload=payload,
            reason=f"{request.agent}: {payload['title']}",
            severity="high" if request.kind in _HIGH_RISK_KINDS else "warning",
            chat_id=self.chat_id,
            task_id=self.task_id,
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=self.ttl_seconds),
        )
        verdict = await self._answer_of(record, request)
        if rules is not None and offer is not None and verdict.allowed and await _rule_taken(record.id):
            await rules.remember(request.agent, offer)
        return verdict

    async def _answer_of(self, record: ApprovalRecord, request: PermissionRequest) -> PermissionVerdict:
        answered = self.answers.expect(record.id)
        try:
            # A decision made while the request was still being announced (a slow channel push) found nobody waiting.
            decided = await ApprovalRegistry.get_approval(record.id)
            if decided is not None and decided.status != "PENDING":
                verdict = verdict_of(decided.status, note_of(decided))
                return await self._confirm_before_execution(decided.id, verdict)
            async with asyncio.timeout(self.ttl_seconds):
                verdict = await answered
                return await self._confirm_before_execution(record.id, verdict)
        except TimeoutError:
            logger.info("external_agent_permission_unanswered approval=%s agent=%s", record.id, request.agent)
            await _withdraw(record.id, status="TIMEOUT", note="Auto-Rejected: no answer in time")
            return PermissionVerdict(allowed=False, message=NO_ANSWER_MESSAGE)
        except asyncio.CancelledError:
            # The turn ended while the person was still deciding: close the card, though this task is being cancelled.
            await asyncio.shield(_withdraw(record.id, status="CANCELLED", note="Withdrawn: the turn ended"))
            raise
        finally:
            self.answers.forget(record.id)

    async def _confirm_before_execution(self, approval_id: str, verdict: PermissionVerdict) -> PermissionVerdict:
        """Re-check a task approval's bound run after the decision was persisted and before the agent executes it."""
        if not verdict.allowed or self.task_id is None:
            return verdict
        if await ApprovalRegistry.task_approval_active(approval_id):
            return verdict
        logger.warning(
            "external_agent_permission_inactive_before_execution approval=%s task=%s", approval_id, self.task_id
        )
        return PermissionVerdict(allowed=False, message=TASK_RUN_INACTIVE_MESSAGE)


async def _rule_taken(approval_id: str) -> bool:
    """Whether the person took the standing-rule offer along with their approval; an unreadable record means no."""
    try:
        return rule_granted(await ApprovalRegistry.get_approval(approval_id))
    except Exception:
        logger.warning("external_agent_permission_grant_unreadable approval=%s", approval_id, exc_info=True)
        return False


async def _withdraw(approval_id: str, *, status: str, note: str) -> None:
    """Close an approval nobody decided; a failure leaves it to the expiry sweep, which settles it at ``expires_at``."""
    try:
        await ApprovalRegistry.withdraw(approval_id, status=status, note=note)
    except Exception:
        logger.warning("external_agent_permission_withdraw_failed approval=%s", approval_id, exc_info=True)
