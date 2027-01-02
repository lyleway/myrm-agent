# channels/routing/commands/router_commands/

## 架构概述

Router 命令 mixin 域：`mixin.py` 把各命令族 mixin 组合成 `RouterCommandsMixin`，各命令族一个模块。上级：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 门面 | 聚合门面，导出全部 mixin 与 `DraftAction` | ✅ |
| `mixin.py` | 核心 | 组合基类 `RouterCommandsMixin` | ✅ |
| `approval.py` / `approval_end.py` | 核心 | 审批命令与审批超时/被取代收尾；按钮点击落在被扣留回复（`outbound_draft`）或外部 Agent 的权限请求（`external_agent_permission`）上时，`resolve_approval` 之后只更新原卡片，不恢复 Agent 运行（前者已发出或释放，后者已唤醒等它的委托回合）；谁能作答由 `approval_policy.py` 的 `may_decide` 一条规则裁定，文字回答、反应与按钮点击共用；聊天没有等待中的请求时，按钮点击只有 owner 能决定，已定案的审批不校验点击者、只把卡片改成已处理；文字回答与反应在取走审批之前判断，按钮点击恢复运行前再确认等待的仍是判断时的那条请求；被拒的回答记 INFO 日志后丢弃、不回复，审批保持待答；群聊里作答的永久允许（文字、反应、批量里的某一项）按「允许一次」取走审批，审批卡在状态行下注明没有保存（渠道没有可编辑的卡片时，同一句作为对该回答的回复发出）并记一条 WARNING，按钮不带永久允许；聊天没有等待的请求时，文字回答得到「没有待审批请求」的回复，反应则静默丢弃（几位成员的反应同时到达时，请求已被前一条取走） | ✅ |
| `approval_policy.py` | 核心 | 审批的权限规则：`may_decide` 判断谁能取走聊天里等待的那条审批请求，提问人取自请求本身（请求或回答任一方说是群聊，`is_group_chat` 就按群聊算，因为群聊标志只在说「是」时才算证据，而无法判断的渠道报成私聊）：私聊谁发的都算，群聊只有发起审批的成员，回答没有发送者、或提问人未知时无人能取；`without_standing_grant` 把回答里的永久允许（`allow_always`）改成允许一次，返回新值、不改解析结果：永久允许记在作答成员的账号上，之后该账号的每条同类请求都放行，在群里群外都一样，而群聊是混合信任的场合，所以只有私聊作答才保存；`log_refusal` 记录被拒的回答；`approval_outcome_key` 按记录真实终态（`APPROVED`/`REJECTED`）选卡片结果文案，`TIMEOUT`/`CANCELLED` 等失效终态落 `approval_already_resolved` | ✅ |
| `delegation.py` | 核心 | `/delegate` 委派与审批交接 | ✅ |
| `draft.py` | 核心 | `/draft` 决定与 `DraftAction` | ✅ |
| `goals.py` | 核心 | `/goal`、`/subgoal`、`/background`、`/handoff` | ✅ |
| `memory.py` | 核心 | `/status`、`/kanban`、`/learn`、`/memory` | ✅ |
| `modes.py` | 核心 | `/yolo`、`/personality`、`/steer`、`/queue` | ✅ |
| `quota.py` | 核心 | `/quota` | ✅ |
| `session.py` | 核心 | `/new`、`/compact`、`/retry`、`/undo`、话题命令 | ✅ |
| `stop.py` | 核心 | `/stop` 与会话中止 | ✅ |

## 依赖关系

- `mixin.py` → `approval.py`
- `mixin.py` → `approval_end.py`
- `approval.py` → `approval_policy.py`
- `mixin.py` → `delegation.py`
- `mixin.py` → `draft.py`
- `mixin.py` → `goals.py`
- `mixin.py` → `memory.py`
- `mixin.py` → `modes.py`
- `mixin.py` → `quota.py`
- `mixin.py` → `session.py`
- `mixin.py` → `stop.py`
