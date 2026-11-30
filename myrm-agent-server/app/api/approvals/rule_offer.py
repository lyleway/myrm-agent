"""Taking up the standing rule an external agent's permission request offers, along with approving it.

[INPUT]
- app.core.security.host_trust::trust_zone_of, zone_trusts_host_tools (POS: 这条连接是否是服务器信任其代用户操作本机的连接)
- app.core.utils.errors::StandardHTTPException (POS: the error envelope every endpoint answers with)
- app.services.approvals.external_agent_permission::ACTION_TYPE (POS: 外部 Agent 权限请求的审批类型)

[OUTPUT]
- takes_rule_offer: whether this decision takes up the rule, refusing the connections that may not

[POS]
批准外部 Agent 的权限请求时附带 allow_always，即采纳该请求提议的常驻规则。规则让之后的请求无需再问，所以只有受信连接可以
创建：远程连接在决定该请求之前就以 409（reason=remote）被拒，人仍可「仅此一次」放行；前端把任何 403 当登录失效，所以不回 403。
"""

from __future__ import annotations

from fastapi import Request

from app.core.security.host_trust import trust_zone_of, zone_trusts_host_tools
from app.core.utils.errors import StandardHTTPException
from app.database.models.approval import ApprovalRecord
from app.schemas.responses import BusinessCode, ErrorDetail
from app.services.approvals.external_agent_permission import ACTION_TYPE as EXTERNAL_AGENT_PERMISSION


def takes_rule_offer(request: Request, record: ApprovalRecord, decision: str, allow_always: bool) -> bool:
    """Whether approving ``record`` also takes up its standing rule; raises 409 for a connection that may not create one."""
    if not (decision == "approve" and allow_always and record.action_type == EXTERNAL_AGENT_PERMISSION):
        return False
    if not zone_trusts_host_tools(trust_zone_of(request)):
        raise StandardHTTPException(
            409,
            BusinessCode.RESOURCE_CONFLICT,
            "Standing permission rules cannot be created over this connection.",
            [ErrorDetail(field="reason", issue="remote")],
        )
    return True
