# services/external_agents/session_import/

## 架构概述

外部 Agent（Claude Code、Codex、qwen 等）自己保存的会话：列出来，并导入成 Myrm 的聊天。来源（读 Claude Code 的会话文件、问 Codex 的 app-server、问 ACP Agent 的 `session/list`）在 harness 的 `open_session_source`，那里不认识 Myrm；这里只做业务编排：谁可以问、能读哪些 Agent、列表里谁已被持有、把会话渲染成消息并落库。上级文档：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 门面：外部只从这里导入 | ✅ |
| `errors.py` | 契约 | `SessionImportFailure`（客户端要区分的每一种拒绝：Agent 不存在 / 不支持 / 要文件夹 / 文件夹无效 / 会话不存在 / 游标无效 / 存储读不出 / 看板任务在用 / 无内容 / 太大）、`SessionImportError(reason, message)`（消息只进日志，客户端按 `reason` 自己措辞）、`from_source_error`（来源的失败码一一对应一个拒绝） | ✅ |
| `gate.py` | 门闸 | `import_unavailable(trust_zone)`：托管部署（`allows_session_import` 为假）→ `DEPLOYMENT`；否则连接不被信任可用宿主工具（远程连接，区域缺失或未知也算）→ `REMOTE`；否则 `None`。这是「不让远程浏览器读到机主历史」的策略，不是对已在本机运行的进程的边界 | ✅ |
| `agents.py` | 核心 | `ImportableAgent(name, backend, source)`：一个 Agent、它是哪一种、它的会话来源；`scope(folder)` 把请求里的文件夹转成来源接受的写法（展开 `~`、必须绝对路径、规范化；按文件夹作答的 Agent 必须给出）。`importable_agents()`：用户配置的 Agent（没配置时是本机检测到的 CLI；只读 `externalAgents` 这一项，不要求已配模型服务商，该项因密钥丢失解不开时按没配置处理）经与聊天委托同一个 `agent_runtime_configs` 得到各自的运行方式，再问 `open_session_source`，没有可读会话的 Agent 不列出 | ✅ |
| `holding.py` | 核心 | 谁已经持有一段会话：`imported_chat_id(agent, session)`（`imp_` + `sha256(agent\0session)` 前 24 位，同一段会话每次导入都是同一个聊天 id）；`holdings(db, agent, session_ids)` 合并三类持有者——续接它的聊天（可续接）、此前导入的聊天（只有历史）、续接它的看板任务 | ✅ |
| `listing.py` | 核心 | `list_agent_sessions`：来源给的一页（顺序与游标原样交还）+ 每条标上持有它的 `chat_id`（在回收站的不给，导入会把它恢复）/ `task_id`，让列表能「打开」而不是再导入一遍 | ✅ |
| `render.py` | 核心 | 把来源的轮次渲染成聊天消息：同一方连续的轮次并成一条、空轮次不成消息；工具调用只留一行摘要（工具名 + 最能说明的参数 + 非零退出码），不留输出与推理（输出最长、最可能带凭据）；每条消息经 `scrub_sensitive_data`；发送时间沿用来源给的，缺失或不递增的按毫秒顺延，保证按 `(created_at, id)` 读回时顺序不乱 | ✅ |
| `importer.py` | 核心 | `import_agent_session`：读会话 → 渲染 → 一个写事务里落库（聊天、消息、召回索引，任何一步失败整体回滚）。已有持有者就返回它（回收站里的恢复；只有看板任务持有则 `in_use_by_task`，不拆成两个归属）。聊天是普通聊天（`action_mode=agent`、非无痕）；原文件夹仍存在且能当工作区时才写续接记录，记录里的目录就是聊天的工作区字符串，下一回合在同一目录续接；否则只留历史（`continues=false`） | ✅ |

## 设计要点

- **导入不被学习**：直接写库，不经任何模型、记忆提取或技能保存；提取队列由新消息驱动，导入的聊天不继续就不会被学习。聊天不是无痕的：外部 CLI 会话记录不写进无痕聊天，而「能在原目录续接」正是导入的价值；隔离靠的是直接写库、脱敏、与无痕同步链路分开。
- **幂等**：聊天 id 由 `(agent, session)` 决定；并发的两次导入由写锁串行，后到的拿到先到的聊天（`created=false`）。
- **文件夹是不可信输入**：会话里记的目录经 `resolve_recorded_workspace`——过宽（家目录、`/`）、不存在、不是目录都丢弃，不会成为沙箱的写根。
- **读不到不是用户的错**：来源失败（CLI 没应答、文件不可读）是 `source_unavailable`，API 层回 424。
