"""The standing permission rules of a chat: what the person let external agents do without asking, to look at and take back.

[INPUT]
- app.services.external_agents.permission_rules::PermissionRule, PermissionRuleStore, RuleKind (POS: 一个聊天的常驻权限规则及其持久化)

[OUTPUT]
- router: permission-rule endpoints, mounted under /external-agents/permission-rules

[POS]
外部 Agent 常驻权限规则的 HTTP 层。规则只在审批卡上、批准某个请求的同时创建（`POST /approvals/{id}/resolve` 带 `allow_always`，
受信连接才行），这里只读与收回：收回只会收紧权限，所以任何已鉴权的连接都可以。三个接口都是幂等的，未知聊天与未知规则
回答空列表与原样的列表，不回 404。列表只含仍有效的规则，不暴露规则的内部摘要与文件夹集合（`label` 已是展示给人的说明）。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from app.services.external_agents.permission_rules import PermissionRule, PermissionRuleStore, RuleKind

router = APIRouter()

_store = PermissionRuleStore()

_ChatId = Annotated[str, Query(min_length=1, description="The chat whose rules are asked for")]


class PermissionRuleResponse(BaseModel):
    id: str
    agent: str = Field(description="The external agent the rule was given for; it covers no other")
    kind: RuleKind
    label: str = Field(description="What the rule covers, as the person was told: the command or the folders")
    created_at: float = Field(description="Epoch seconds")
    expires_at: float = Field(description="Epoch seconds; the rule covers nothing from then on")

    @classmethod
    def of(cls, rule: PermissionRule) -> PermissionRuleResponse:
        return cls(
            id=rule.id,
            agent=rule.agent,
            kind=rule.kind,
            label=rule.label,
            created_at=rule.created_at,
            expires_at=rule.expires_at,
        )


class PermissionRulesResponse(BaseModel):
    rules: list[PermissionRuleResponse] = Field(description="The rules still standing, oldest first")


async def _standing(chat_id: str) -> PermissionRulesResponse:
    return PermissionRulesResponse(rules=[PermissionRuleResponse.of(rule) for rule in await _store.live(chat_id)])


@router.get("")
async def list_permission_rules(chat_id: _ChatId) -> PermissionRulesResponse:
    """The rules of the chat that still stand."""
    return await _standing(chat_id)


@router.delete("/{rule_id}")
async def revoke_permission_rule(rule_id: str, chat_id: _ChatId) -> PermissionRulesResponse:
    """Take one rule back; answers the rules that remain."""
    await _store.remove(chat_id, rule_id)
    return await _standing(chat_id)


@router.delete("")
async def clear_permission_rules(chat_id: _ChatId) -> PermissionRulesResponse:
    """Take every rule of the chat back."""
    await _store.clear(chat_id)
    return await _standing(chat_id)
