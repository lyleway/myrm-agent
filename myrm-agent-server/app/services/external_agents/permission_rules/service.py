"""The standing rules of one chat, as the broker of its delegated turns consults them.

[INPUT]
- myrm_agent_harness.toolkits.acp.types::PermissionRequest (POS: 外部 Agent 委托协议：权限请求)
- .candidate::RuleCandidate, assess (POS: 一个请求对应的规则候选)
- .model::PermissionRule, RULE_TTL_SECONDS (POS: 规则的值类型)
- .store::PermissionRuleStore (POS: 规则在聊天行上的持久化)

[OUTPUT]
- ChatPermissionRules: ``assess`` a request into a candidate, ask whether a rule ``permits`` it, ``remember`` it as a rule

[POS]
The seam between the broker and the rules. Everything here fails toward asking: a request that cannot be assessed has no
candidate, a store that cannot be read permits nothing, and a rule that cannot be saved is lost without failing the
turn that was just allowed. A rule that would widen what runs unasked is never worth a failed turn, and a failed turn
is worth less than one more question.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING
from uuid import uuid4

from .candidate import RuleCandidate, assess
from .model import RULE_TTL_SECONDS, PermissionRule
from .store import PermissionRuleStore

if TYPE_CHECKING:
    from myrm_agent_harness.agent.security.types import SecurityConfig
    from myrm_agent_harness.toolkits.acp.types import PermissionRequest

logger = logging.getLogger(__name__)


def _covers(rule: PermissionRule, agent: str, candidate: RuleCandidate) -> bool:
    if rule.agent != agent or rule.kind != candidate.kind:
        return False
    if candidate.kind == "execute":
        return rule.key == candidate.key
    return set(candidate.roots) <= set(rule.roots)


class ChatPermissionRules:
    """The rules of chat ``chat_id``, applied to requests of delegated turns that work in ``workspace`` and ``roots()``.

    ``roots`` is asked at every request (the person grants and takes back folders while the conversation goes on) and
    ``security`` is the chat's effective security configuration, which the permission engine judges file writes by.
    """

    def __init__(
        self,
        *,
        chat_id: str,
        workspace: str,
        roots: Callable[[], Sequence[str]],
        security: Callable[[], SecurityConfig],
        store: PermissionRuleStore | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._chat_id = chat_id
        self._workspace = workspace
        self._roots = roots
        self._security = security
        self._store = store or PermissionRuleStore(clock)
        self._clock = clock

    def assess(self, request: PermissionRequest) -> RuleCandidate | None:
        """The rule ``request`` qualifies for, or ``None`` when it is asked every time."""
        try:
            return assess(request, workspace=self._workspace, roots=self._roots(), security=self._security)
        except Exception:  # a defect in judging must cost a question, never fail the agent's turn
            logger.warning(
                "external_agent_permission_rule_assess_failed agent=%s kind=%s", request.agent, request.kind, exc_info=True
            )
            return None

    async def permits(self, agent: str, candidate: RuleCandidate) -> bool:
        """Whether a rule the person gave for ``agent`` still stands for ``candidate``."""
        try:
            rules = await self._store.live(self._chat_id)
        except Exception:  # an unreadable store permits nothing
            logger.warning("external_agent_permission_rules_unreadable chat=%s", self._chat_id, exc_info=True)
            return False
        return any(_covers(rule, agent, candidate) for rule in rules)

    async def remember(self, agent: str, candidate: RuleCandidate) -> None:
        """Keep ``candidate`` as a rule of ``agent``, for ``RULE_TTL_SECONDS``."""
        now = self._clock()
        rule = PermissionRule(
            id=uuid4().hex,
            agent=agent,
            kind=candidate.kind,
            label=candidate.label,
            created_at=now,
            expires_at=now + RULE_TTL_SECONDS,
            key=candidate.key,
            roots=candidate.roots,
        )
        try:
            await self._store.add(self._chat_id, rule)
        except Exception:  # the request in hand was allowed; a rule not saved only means the next one is asked
            logger.warning("external_agent_permission_rule_not_saved chat=%s", self._chat_id, exc_info=True)
