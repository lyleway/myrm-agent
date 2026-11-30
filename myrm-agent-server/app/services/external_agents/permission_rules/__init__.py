"""Standing answers to an external agent's permission requests: the middle step between asking every time and ``allow_all``.

[INPUT]
- .candidate::RuleCandidate, shown_whole (POS: 一个请求对应的规则候选，及其是否整体展示给了人)
- .model::PermissionRule, RuleKind, RULE_TTL_SECONDS, MAX_RULES (POS: 规则的值类型)
- .service::ChatPermissionRules (POS: 单个聊天的规则，供代理人的权限仲裁器查询)
- .store::PermissionRuleStore (POS: 规则在聊天行上的持久化)

[OUTPUT]
- ChatPermissionRules, RuleCandidate, shown_whole: what the chat's permission broker uses
- PermissionRule, PermissionRuleStore, RuleKind, RULE_TTL_SECONDS, MAX_RULES: what the rules API and the stored form use

[POS]
Host-side half of "always allow" for external agents. The harness knows two permission modes and is unchanged; the rule
layer sits in ``ChatPermissionBroker.decide`` of a chat and answers before a person is asked. Only a chat has rules (a
kanban task's broker holds none), and only a person creates one, by saying so while allowing one request.
"""

from .candidate import RuleCandidate, shown_whole
from .model import MAX_RULES, RULE_TTL_SECONDS, PermissionRule, RuleKind
from .service import ChatPermissionRules
from .store import PermissionRuleStore

__all__ = [
    "MAX_RULES",
    "RULE_TTL_SECONDS",
    "ChatPermissionRules",
    "PermissionRule",
    "PermissionRuleStore",
    "RuleCandidate",
    "RuleKind",
    "shown_whole",
]
