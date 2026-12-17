"""Copy a stopped turn shows its reader, and the SSE chunks that carry it.

[INPUT]
- app.schemas.streaming::SSEEnvelope (POS: envelope every SSE chunk is serialised through)
- app.services.agent.stream_session.stream_session_types::AgentStreamSession (POS: per-turn session whose locale picks the language of the copy)
- myrm_agent_harness.api.security::MissingSemanticsBlockedError, PrivacyFailClosedViolationError (POS: the two gate verdicts that end a turn with an explanation)

[OUTPUT]
- BUDGET_EXHAUSTED_NOTICE, PRIVACY_BLOCKED_HEADER, PRIVACY_BLOCKED_FIELDS, GATE_BLOCKED_HEADER, GATE_BLOCKED_FIELDS, GATE_POLICY_NOTE: user-visible copy keyed by ``en`` / ``zh``
- stream_locale: maps a chat locale to one of those two keys
- budget_exhausted_notice: the pause message of an exhausted goal budget, in the language of the chat
- privacy_blocked_chunks, missing_semantics_blocked_chunks: the chunks that close a turn the privacy ladder or the semantics gate stopped

[POS]
What a stopped turn tells the reader; ``stream_loop`` decides when a turn stops.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator

from myrm_agent_harness.api.security import (
    MissingSemanticsBlockedError,
    PrivacyFailClosedViolationError,
)

from app.schemas.streaming import SSEEnvelope
from app.services.agent.stream_session.stream_session_types import AgentStreamSession

logger = logging.getLogger(__name__)


# User-visible stream copy. The web UI renders the SSE ``message`` payload verbatim, so it
# follows the chat locale instead of a single hard-coded language.
BUDGET_EXHAUSTED_NOTICE: dict[str, str] = {
    "en": "\n\n**Budget exhausted — the task paused automatically.**",
    "zh": "\n\n**预算已耗尽，任务自动暂停。**",
}
PRIVACY_BLOCKED_HEADER: dict[str, str] = {
    "en": "🛑 **Execution blocked by the privacy fail-closed ladder**",
    "zh": "🛑 **执行已被隐私安全门禁阻断 (Privacy Fail-Closed Ladder)**",
}
PRIVACY_BLOCKED_FIELDS: dict[str, dict[str, str]] = {
    "en": {
        "level": "Level",
        "violation": "Violation",
        "reason": "Reason",
        "target": "Target path",
    },
    "zh": {
        "level": "违规层级",
        "violation": "违规类型",
        "reason": "阻断原因",
        "target": "目标路径",
    },
}
GATE_BLOCKED_HEADER: dict[str, str] = {
    "en": "🛑 **Execution blocked by the safety gate (MissingSemantics Gate)**",
    "zh": "🛑 **执行已被安全门禁阻断 (MissingSemantics Gate)**",
}
GATE_BLOCKED_FIELDS: dict[str, dict[str, str]] = {
    "en": {
        "code": "Error code",
        "policy": "Gate policy",
        "missing": "Missing component",
        "hint": "Suggested fix",
    },
    "zh": {
        "code": "错误代号",
        "policy": "门禁策略",
        "missing": "缺失组件",
        "hint": "修复建议",
    },
}
GATE_POLICY_NOTE: dict[str, str] = {
    "en": " (silent degradation or bare execution is not allowed)",
    "zh": "（严禁静默降级/裸跑）",
}


def stream_locale(locale: str | None) -> str:
    """Two-way stream copy: Chinese readers get Chinese, everyone else gets the English baseline."""
    return "zh" if (locale or "en").lower().startswith("zh") else "en"


def budget_exhausted_notice(session: AgentStreamSession) -> str:
    """The pause message of an exhausted goal budget, in the language of the chat the turn belongs to."""
    return BUDGET_EXHAUSTED_NOTICE[stream_locale(getattr(session.params, "locale", None))]


def privacy_blocked_chunks(session: AgentStreamSession, err: PrivacyFailClosedViolationError) -> Iterator[str]:
    """Close a turn the privacy ladder stopped: the structured event, its explanation, and the ``message_end``."""
    lang = stream_locale(getattr(session.params, "locale", None))
    logger.error(
        "PrivacyFailClosedViolationError intercepted in stream_loop: level=%s, type=%s, target=%s",
        err.verdict.level,
        err.verdict.violation_type,
        err.target_path,
    )
    blocked_payload = {
        "type": "privacy_ladder_blocked",
        "messageId": session.params.message_id,
        "level": (err.verdict.level.value if err.verdict.level else "unknown"),
        "violation_type": (err.verdict.violation_type.value if err.verdict.violation_type else "unknown"),
        "reason": err.verdict.reason,
        "target_path": err.target_path,
    }
    yield SSEEnvelope.from_any(blocked_payload).to_sse_chunk()
    privacy_copy = PRIVACY_BLOCKED_FIELDS[lang]
    error_message = (
        f"\n\n{PRIVACY_BLOCKED_HEADER[lang]}\n\n"
        f"- **{privacy_copy['level']}**: `{err.verdict.level}`\n"
        f"- **{privacy_copy['violation']}**: `{err.verdict.violation_type}`\n"
        f"- **{privacy_copy['reason']}**: {err.verdict.reason}\n"
        f"- **{privacy_copy['target']}**: `{err.target_path}`\n"
    )
    yield SSEEnvelope.from_any(
        {
            "type": "message",
            "messageId": session.params.message_id,
            "data": error_message,
        }
    ).to_sse_chunk()
    yield SSEEnvelope.from_any(
        {
            "type": "message_end",
            "messageId": session.params.message_id,
            "completion_status": "privacy_ladder_blocked",
        }
    ).to_sse_chunk()


def missing_semantics_blocked_chunks(session: AgentStreamSession, err: MissingSemanticsBlockedError) -> Iterator[str]:
    """Close a turn the semantics gate stopped: the structured event, its explanation, and the ``message_end``."""
    lang = stream_locale(getattr(session.params, "locale", None))
    # Decorator-raised blocks carry no contract; the exception's own fields are always populated.
    contract = err.contract
    blocked_category = str(contract.category) if contract else err.component_name
    blocked_message = contract.user_message if contract else (err.detail or str(err))
    blocked_hint = err.repair_hint or ""
    logger.error(
        "MissingSemanticsBlockedError intercepted in stream_loop: code=%s, category=%s, msg=%s",
        err.error_code,
        blocked_category,
        err,
    )
    blocked_payload = {
        "type": "missing_semantics_blocked",
        "messageId": session.params.message_id,
        "error_code": err.error_code,
        "category": blocked_category,
        "policy": err.policy.value,
        "message": blocked_message,
        "remediation_hint": blocked_hint,
        "detail": err.detail,
    }
    yield SSEEnvelope.from_any(blocked_payload).to_sse_chunk()
    gate_copy = GATE_BLOCKED_FIELDS[lang]
    error_message = (
        f"\n\n{GATE_BLOCKED_HEADER[lang]}\n\n"
        f"- **{gate_copy['code']}**: `{err.error_code}`\n"
        f"- **{gate_copy['policy']}**: `{err.policy.value}`{GATE_POLICY_NOTE[lang]}\n"
        f"- **{gate_copy['missing']}**: {blocked_message}\n"
        f"- **{gate_copy['hint']}**: {blocked_hint}\n"
    )
    yield SSEEnvelope.from_any(
        {
            "type": "message",
            "messageId": session.params.message_id,
            "data": error_message,
        }
    ).to_sse_chunk()
    yield SSEEnvelope.from_any(
        {
            "type": "message_end",
            "messageId": session.params.message_id,
            "completion_status": "missing_semantics_blocked",
        }
    ).to_sse_chunk()
