# permission_rules/

## 架构概述

外部 Agent 权限请求的「常驻允许」（Server 业务层）。harness 只有「每次问」与 `allow_all` 两种权限模式，保持不变；本包是两者之间的一级：人在聊天里放行某一条请求时顺带说「在本对话中始终允许」，之后同一类请求不再问。规则只活在聊天的委托回合里（`ChatPermissionBroker.decide` 先于发审批询问规则）；看板任务的 broker 不持有规则，其审批卡也不提供「始终允许」。

两条原则决定了全部设计：

- **规则只认 Agent 原样发来的请求**：判断读 `request.input` / `request.paths`，不读给人看的载荷（`permission_payload` 为展示做了脱敏与截断：命令 2 000 字符、路径 20 条）。人没有读完整的请求不提供规则（`shown_whole` 校验载荷与原请求一致）。
- **凡不确定都回到「问」**：`assess` 报错得不到候选、存储读不出什么都不放行、规则存不下只丢这一条而不让刚放行的回合失败。没有任何一条路径让规则「猜」出一个放行。

两种规则：

- **`execute`**：只放行「同一个请求」。命令必须是纯文本（字符集 `[A-Za-z0-9_./:=@%+, -]`，不含引号、展开、通配、花括号、管道与重定向、换行，不以 `NAME=value` 或 `-` 开头，≤ 300 字符）；密钥是 `{agent, tool, kind, 去掉仅展示字段（`description`、`reason`）的整个 input, paths, workspace, 排序后的文件夹集合}` 的规范 JSON 摘要，所以多一个字段、换一个文件夹、换一个 Agent 都是另一条请求。没有前缀、模式或通配。Codex 把命令交给系统 shell 跑时，harness 已把 `<shell> -lc '<脚本>'` 的外壳剥掉，请求里的 `command` 就是脚本本身，与 Claude 的 `Bash` 同样判断 [实测]。请求里带升级字段（名字含 `grant` / `sandbox` / `escalat` / `privilege` / `permission` / `network` 且非空，递归到 6 层，更深的不读即不信）一律不提供。
- **`edit`**：放行聊天文件夹内的文件写入。必须同时满足：权限引擎对这些路径的 `file_write` 求值为 ALLOW；路径经 `opened_path` 解开所有链接后都落在本聊天的文件夹（工作文件夹加人授予的额外文件夹）内，且不是文件夹本身；不是引擎自己守护的文件（密钥、指令文件、git hooks 与配置、会话证据）；不是 `execution_bearing` 排除表里的文件（见下）；最内层文件夹不是家目录或其上层；input 里点名的文件与 `paths` 一致且最多 10 个；补丁里只有 add / update（含删除或重命名的补丁不放行）。`delete` / `move` 与其余种类永不提供规则。

**排除表（`execution_bearing`）**：权限引擎默认放行写入 `.github/workflows`、`.husky`、`.mcp.json` 等 [实测]，但写这些文件就是让下一次 `git commit`、`npm test`、CI 做人没读过的事。编辑规则因此不覆盖：根下任何以 `.` 开头的文件或文件夹、`node_modules` 等被当代码加载的目录、构建 / 任务 / 包 / 容器 / CI 定义文件、各种 shell 脚本、`*.config.*`、`requirements*.txt` 以及任何带执行位的现有文件。这张表是下限而非证明：源码文件会被项目自己的命令运行，哪些命令可以不问就是 `execute` 规则的事。判断对**每一个**包含该文件的文件夹进行，所以在 `.github` 里授予的文件夹不会藏起它所在的位置。

**生命周期**：规则每次请求都对**当时**的文件夹集合重新判定（`ChatPermissionRules.roots` 是回调），人收回一个文件夹后，覆盖它的规则立刻不再放行，不会复活；存于聊天行的 JSON 列 `external_agent_permission_rules`，服务重启后仍在；存活 8 小时（`RULE_TTL_SECONDS`），每个聊天最多 50 条（`MAX_RULES`），同一 Agent 同一件事再批准只续期；无痕聊天、不存在的聊天什么也不存；分叉与存档恢复显式构造新聊天，不继承；上下文 flush 只重置 `external_cli_sessions`，规则原样保留。存储里读不全的条目永远不放行、下一次写入时丢弃。

**授予只属于人**：只有 `ApprovalRegistry.resolve_approval(remember=True)` 在审批路由确认连接受信后才会把 `rule_granted` 写进载荷；`edited_payload` 不能设置 `rule_offer` / `rule_granted`（注册表对外部权限记录一律剥掉这两个键）。broker 在回合拿到「已放行」之后，读回已决定的审批记录里的 `rule_granted` 才 `remember`。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 门面：导出 `ChatPermissionRules`、`RuleCandidate`、`shown_whole`、`PermissionRule`、`PermissionRuleStore`、`RuleKind`、`RULE_TTL_SECONDS`、`MAX_RULES` | ✅ |
| `model.py` | 核心 | 值类型：`PermissionRule`（冻结 dataclass：`id` / `agent` / `kind` / `label` / `created_at` / `expires_at`，`execute` 规则带 `key`，`edit` 规则带规范路径 `roots`；`live(now)`）、存储形态 `rule_to_json` / `rule_from_json`（任何一处缺失、类型不对或为空即解析为 `None`，`execute` 的 key 必须是 64 位十六进制且不带 roots，`edit` 必须有 roots 且无 key）、`RULE_TTL_SECONDS`、`MAX_RULES`。规则是数据不是行为：请求是否被覆盖由 `candidate` 对原始请求判定，规则只记人已经答应过哪些候选 | ✅ |
| `candidate.py` | 核心 | 准入：`assess(request, workspace, roots, security)` 把一条请求读成唯一一个 `RuleCandidate`（`kind` / `label` / `execute` 的 `key` / `edit` 的 `roots`）或 `None`；`shown_whole(candidate, request, payload)` 校验给人看的载荷是否完整呈现了候选所代表的东西（路径逐条相等，`execute` 另需整个 `tool_input` 相等）；`RuleCandidate.offer()` 给审批卡的提议（`kind` / `label` / `ttl_seconds`）。引擎求值走 harness 的 `evaluate_tool_call("file_write", …)`，文件打开与包含判断走 `core.security.path`（`opened_path` / `is_canonical_subpath` 与四个守护文件判别），文件工具的路径参数走 `core.security.tool_registry`。`MAX_EDIT_PATHS`、`MAX_COMMAND_CHARS` | ✅ |
| `execution_bearing.py` | 核心 | 编辑规则的排除表：`is_execution_bearing(path, root)`（两个参数都是 `realpath` 产物；不在 root 之下也算「是」，表不必先被告知文件在里面才能说不）。隐藏文件 / 文件夹、被当代码加载的目录、构建与部署定义、脚本、配置即代码、依赖清单与带执行位的现有文件 | ✅ |
| `store.py` | 核心 | `PermissionRuleStore(clock)`：`live(chat_id)`（未过期、读得全的规则，最早的在前，读不写）、`add`（写锁内先读，丢掉已过期与被新规则取代的，再保留最新的 `MAX_RULES` 条）、`remove`（未知 id 不改变任何东西）、`clear`。持久化经 `ChatPermissionRuleRepository`，写在聊天行上 | ✅ |
| `service.py` | 核心 | `ChatPermissionRules(chat_id, workspace, roots, security, store, clock)`：broker 与规则之间的接缝。`assess` 把请求读成候选（判定中的任何异常记 WARNING 并当作没有候选）、`permits(agent, candidate)` 问是否有仍然有效的规则覆盖它（存储读不出记 WARNING 并不放行；`execute` 比对 key，`edit` 要求候选的文件夹是规则文件夹的子集）、`remember(agent, candidate)` 把候选存成 8 小时的规则（存不下记 WARNING，不让刚放行的回合失败） | ✅ |

## 依赖

- `myrm_agent_harness.toolkits.acp.types.PermissionRequest` — 请求的原始字段
- `myrm_agent_harness.agent.security.{engine,types}` — `edit` 候选要求引擎对 `file_write` 给 ALLOW
- `myrm_agent_harness.core.security.{path,tool_registry}` — 工具实际打开的文件、规范路径包含判断、引擎自己守护的文件、文件工具的路径参数
- `app.database.repositories.chat_permission_rule_repo` / `app.database.factory.acquire_write_lock` / `app.platform_utils.get_session_factory` — `store.py` 的持久化与写锁
- 被 `app.services.external_agents.permission_broker`（先于发审批询问规则、整体展示时提议规则、批准后读回授予）与 `app.api.external_agents.rules_router`（列出与收回）使用；由 `app.ai_agents.general_agent.external_agents` 只在聊天入口装配
