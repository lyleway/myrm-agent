"""Kanban API routes — whether this connection may run a task on an external agent.

[INPUT]
app.api.kanban.http_common::router (POS: Kanban 共享路由)
app.api.kanban.routes.external_agent_gate::may_direct_external_agents (POS: 与拒绝同一个判定)
app.api.kanban.schemas::ExternalAgentAvailability (POS: 响应体)

[OUTPUT]
external_agent_availability: GET /external-agents/availability，这个连接能否把任务交给外部 Agent

[POS]
界面选执行者之前问的一个问题：远程连接会被网关拒绝（409），所以界面只在这里答可以时才给出选项，不向会被拒绝的写请求发出请求。
答案与拒绝共用 `may_direct_external_agents`，两者不会分叉。
"""

from __future__ import annotations

from fastapi import Request

from app.api.kanban.http_common import router
from app.api.kanban.routes.external_agent_gate import may_direct_external_agents
from app.api.kanban.schemas import ExternalAgentAvailability


@router.get("/external-agents/availability", response_model=ExternalAgentAvailability)
async def external_agent_availability(request: Request) -> ExternalAgentAvailability:
    return ExternalAgentAvailability(available=may_direct_external_agents(request))
