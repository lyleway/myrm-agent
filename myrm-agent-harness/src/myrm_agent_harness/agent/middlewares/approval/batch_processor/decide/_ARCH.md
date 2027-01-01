# approval/batch_processor/decide/

## 架构概述

逐工具判定循环，按阶段拆开：`loop.py` 的 `evaluate_calls` 对批内每个调用依次跑各阶段，第一个落定调用的阶段结束该调用的判定，结果写进 `state.py` 的 `Verdicts`（approved / denied / pending 三个列表）；没有阶段落定的调用带着 `CallState` 里累积的审批卡上下文挂起等人审批。`__init__.py` 是唯一门面。上级：[../_ARCH.md](../_ARCH.md)。

## 阶段顺序

1. `preflight.py`：操作符当按键名、不可信入口围栏、只读研究租约，三道门在读任何策略之前拒绝。
2. `policy.py`：权限引擎给首个判定；bash 路由器按 Python 执行的 PTC 脚本（`state.py` 在调用开始时经 `script_reading.read_script` 读一次，后台启动与管道里的程序不经 IPC 服务端，不当脚本读，保持引擎的判定）再叠加：审批卡带脚本命名的工具集合（`ptc_tool_name_full`，允许列表的键）与服务端声明的谨慎提示；脚本每个调用写成字面量的路径参数交给与服务端同一个地板（`script_paths`），任何一个被拒绝即 DENY，其余按写判断的 ASK 保留引擎的码；不放宽判定（MCP 服务端自报的只读不能把 ASK 变成 ALLOW）。付款不在这里裁决：后面的阶段不让任何来源抬升它，留给真人。它是提示层，边界是 IPC 服务端的闸门。
3. `allowlist.py`：ASK 命中 allowlist 条目（脚本的条目键是它命名的整个工具集合）、或命中可信工作区声明的命令前缀（仅限调用启动的那条单条命令）才放行；批量双保险、资金、不可逆社交、受保护指令文件（`is_protected_instruction_write` 读码判定）、其余只能由人答复的调用（`is_human_only` 读码判定，如 Git 钩子与配置、已保存登录的填写）五道门对两类命中一视同仁、不可越过；组织策略忽略 allowlist 时两类命中一并忽略。
4. `allow_gates.py`：任何来源的 ALLOW，遇不可逆社交、资金、不可逆破坏性 shell，或 auto-mode 拒绝阈值被突破，退回 ASK。
5. ALLOW 的落定：`taint.py`（会话污点与工具 sink 冲突则转人工或交安全复核）；无污点时 `allow_review.py`（auto-mode 的外部代理出站复核与 shell 升级复核，通过后放行）。
6. `call_summary.py`：挂起调用的审批卡摘要（工具声明的一句双语摘要，限时取；畸形、超时或报错即丢弃，卡照常发出）；在 reviewer 之前写入上下文，使 reviewer 建议拒绝的卡也带摘要。
7. `hitl.py`：DENY 拒绝；定时运行的 ASK 由作业声明裁决；浏览器域名已在本会话批准则放行；auto-mode 安全复核（资金、社交不可逆与只能由人答复的调用不交复核）；拒绝阈值被突破时 auto-mode 暂停并标高风险。
8. `pending.py`：仍挂起的调用补齐审批卡上下文与恢复时复核所需的摘要。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 门面 | 导出 `evaluate_calls` | ✅ |
| `loop.py` | 核心 | `evaluate_calls`：组装批上下文，逐调用按阶段顺序判定 | ✅ |
| `state.py` | 核心 | `BatchContext`（一批内不变的判定依据）、`CallState`（单个调用的判定、审批卡上下文与读一次的 PTC 脚本 `script`，`spends` 判调用或它携带的脚本是否付款）、`Verdicts`（三个结果列表与落定方式） | ✅ |
| `preflight.py` | 核心 | 读策略之前的三道拒绝门 | ✅ |
| `policy.py` | 核心 | 引擎首个判定、PTC 脚本每个调用的路径处理（路由感知、写语义、人类专属 DENY、保留码）、审批卡的工具集合与谨慎提示；不放宽判定 | ✅ |
| `allowlist.py` | 核心 | allowlist 条目与可信工作区声明前缀的命中、不可越过的五道门、组织策略忽略 allowlist | ✅ |
| `allow_gates.py` | 核心 | ALLOW 的统一复核：社交不可逆、资金、破坏性 shell、auto-mode 暂停 | ✅ |
| `taint.py` | 核心 | 污点 sink 冲突检测；冲突的 ALLOW 退回 ASK，auto-mode 下可由安全复核落定 | ✅ |
| `allow_review.py` | 核心 | 无污点 ALLOW 的 auto-mode 出站复核与 shell 升级复核，通过后放行 | ✅ |
| `call_summary.py` | 核心 | 工具声明的审批卡摘要：限时取、畸形或报错即丢弃，写入 `call_summary` 上下文（reviewer 之前） | ✅ |
| `hitl.py` | 核心 | DENY 拒绝、定时运行的 ASK 裁决、会话域名放行、auto-mode 安全复核（资金、社交不可逆与只能由人答复的调用除外）与暂停标记；审查员排除只在此处生效，依赖第四阶段先于它（`tests/agent/middlewares/approval/test_social_reviewer_exclusion.py` 钉住） | ✅ |
| `pending.py` | 核心 | 挂起调用的审批卡上下文：风险、批量影响、恢复提示、资金与不可逆标记、只能由人答复的调用隐藏「始终允许」（受保护指令文件按引擎的码认；引擎认不出的工具才看它在文件参数里点名的受保护文件）、回滚快照、脚本内容摘要 | ✅ |

## 依赖关系

- `loop.py` → 其余全部阶段模块与 `state.py`
- 各阶段模块 → `state.py`
- `preflight.py` → `../yolo.py`
- `allow_gates.py`、`pending.py` → `../_workspace_snapshot.py`
- `state.py` → `../../script_reading.py`：脚本在调用开始时读一次，各阶段判同一组工具；`policy.py` → `../../script_paths.py`：脚本字面路径的静态预判
- `policy.py`、`allowlist.py`、`allow_review.py`、`hitl.py`、`pending.py` → `agent/security/command_rules.py`：命令文本只经它读取，读的是工具真正执行的那个参数
- `allowlist.py` → `agent/security/workspace_trust/`：信任级别、声明的前缀与前缀匹配谓词
- `allowlist.py`、`pending.py`、`hitl.py` → `agent/security/approval_reason.py`：`is_human_only`、`is_protected_instruction_write` 读引擎写下的码，判定哪些 ASK 只有人能答复、哪个是写指令文件
- `pending.py` → `../../_allow_always.py`：`protected_instruction_file_target` 与「始终允许」的拒绝闸门共用一处判定，卡片隐藏「始终允许」的条件与闸门拒绝记住的条件一致
