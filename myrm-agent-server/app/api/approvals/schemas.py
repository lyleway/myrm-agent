"""How one approval is shown over the API.

[INPUT]
- app.database.models.approval::ApprovalRecord (POS: 审批持久化模型)

[OUTPUT]
- ApprovalRecordResponse: one approval record (including optional task_id) as the global approvals routes and the per-chat routes of a paired phone show it

[POS]
一条审批在接口上的呈现。独立成模块，让全局审批路由与配对手机可用的按会话路由（`app/api/chats/chat/approvals.py`）答出同一组字段。
"""

from __future__ import annotations

from pydantic import BaseModel

from app.database.models.approval import ApprovalRecord


class ApprovalRecordResponse(BaseModel):
    id: str
    action_type: str
    reason: str | None
    severity: str
    payload: dict[str, object]
    status: str
    created_at: str
    chat_id: str | None
    task_id: str | None = None
    expires_at: str | None

    @classmethod
    def from_orm(cls, record: ApprovalRecord) -> ApprovalRecordResponse:
        return cls(
            id=record.id,
            action_type=record.action_type,
            reason=record.reason,
            severity=record.severity,
            payload=record.payload or {},
            status=record.status,
            created_at=record.created_at.isoformat() if record.created_at else "",
            chat_id=record.chat_id,
            task_id=record.task_id,
            expires_at=record.expires_at.isoformat() if record.expires_at else None,
        )
