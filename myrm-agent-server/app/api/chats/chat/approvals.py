"""A paired phone answers the permission requests of the external agents running in its chat.

[INPUT]
- app.api.approvals.schemas::ApprovalRecordResponse (POS: 一条审批在接口上的呈现)
- app.services.approvals.external_agent_permission::ACTION_TYPE (POS: 外部 Agent 权限请求的审批类型)
- app.services.approvals.registry::ApprovalRegistry (POS: 统一的拦截审批注册与唤醒中枢)

[OUTPUT]
- router: GET /{chat_id}/approvals, POST /{chat_id}/approvals/{approval_id}/resolve
- MOBILE_RESOLVABLE_ACTION_TYPES: the approval types a paired phone may decide

[POS]
移动闸门把 `/api/v1/chats/{chat_id}/…` 绑定到配对令牌所属的会话（`pair_token_authorizes_path`），所以会话令牌能到的审批只有本会话的；
全局的 `/api/v1/approvals` 不在移动闸门的任何放行前缀里，对配对令牌不开放。这里只开两条：列出本会话待办的、手机可决议类型的请求，
以及对其中一条给出批准或拒绝。手机只说「批准」或「拒绝」：理由、改写载荷与常驻规则（`allow_always`）都不收（422）。
其余类型的待办只报数量，回电脑处理。
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.approvals.schemas import ApprovalRecordResponse
from app.services.approvals.external_agent_permission import ACTION_TYPE as EXTERNAL_AGENT_PERMISSION
from app.services.approvals.registry import ApprovalRegistry

router = APIRouter(tags=["chats-approvals"])

# Every other type's decision also finishes its own work in api/approvals/router.py's resolve route: resuming a LangGraph
# interrupt, writing a knowledge patch, resuming an MCP elicitation, sending or releasing a held reply, and the JIT check of
# a file's fingerprint. A phone does not reproduce those, so it decides only the type whose decision the registry settles by
# itself: an external agent's permission request (its payload carries no content fingerprint).
MOBILE_RESOLVABLE_ACTION_TYPES: frozenset[str] = frozenset({EXTERNAL_AGENT_PERMISSION})


class ChatApprovalList(BaseModel):
    approvals: list[ApprovalRecordResponse]
    desktop_only: int = Field(description="Pending approvals of this chat that can only be decided on the computer")


class PhoneDecision(BaseModel):
    """The one thing a phone says about a request; a note, an edit or a standing rule is refused, not ignored."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "deny", "reject"]


@router.get("/{chat_id}/approvals", response_model=ChatApprovalList)
async def list_chat_approvals(chat_id: str) -> ChatApprovalList:
    records = await ApprovalRegistry.list_pending_for_chat(chat_id, MOBILE_RESOLVABLE_ACTION_TYPES)
    desktop_only = await ApprovalRegistry.count_pending_for_chat(chat_id, excluding=MOBILE_RESOLVABLE_ACTION_TYPES)
    return ChatApprovalList(
        approvals=[ApprovalRecordResponse.from_orm(record) for record in records],
        desktop_only=desktop_only,
    )


@router.post("/{chat_id}/approvals/{approval_id}/resolve", response_model=ApprovalRecordResponse)
async def resolve_chat_approval(chat_id: str, approval_id: str, body: PhoneDecision) -> ApprovalRecordResponse:
    """Decide one request; 404 when it is not this chat's, not of a type a phone may decide, or no longer pending."""
    record = await ApprovalRegistry.get_approval(approval_id)
    if record is None or record.chat_id != chat_id or record.action_type not in MOBILE_RESOLVABLE_ACTION_TYPES:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval not found")
    # Only the registry's decision is taken here: it wakes the turn that asked, and it is the one place that settles the request.
    decided = await ApprovalRegistry.resolve_approval(approval_id, "approve" if body.decision == "approve" else "deny")
    if decided is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval not found")
    return ApprovalRecordResponse.from_orm(decided)
