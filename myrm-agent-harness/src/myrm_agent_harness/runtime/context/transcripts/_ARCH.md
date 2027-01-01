# runtime/context/transcripts 模块架构

## 架构概览

跨助手会话转录本引擎，两件事：

1. **会话来源**（`SessionSource`）：列出并读取一个外部 Agent 自己保存的对话。能问官方接口就问官方接口（Codex 的 `thread/list` / `thread/read`、ACP 的 `session/list` / `session/load`），只有 Claude Code 没有列表接口，才读它写在本机的转录文件。读出来的都是同一份规范化回合（`CanonicalTranscriptTurn`）。
2. **纯净解析**：Claude Code / Hermes 转录文件的流式去噪解析、沙箱工作区路径重锚（`/workspace`）、两阶段工具输出紧凑规约。

来源与解析按"以真实二进制写出的数据为准"建立：Claude 与 Codex 的夹具来自真实 `claude 2.1.330`、`codex 0.172.0` 与 `qwen 0.28.6` 的输出，不是按文档或猜测写的形状。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 解析器、路径重锚器、规约器与规范数据结构的门面；会话来源模块要启动 Agent 进程，不在门面里导入，由使用方从各自模块导入 | ✅ |
| `types.py` | 核心 | 统一多轮对话数据模型（`CanonicalTranscriptTurn`、`CanonicalToolCall`、`TranscriptParseResult`）与 `arguments_of` | ✅ |
| `sessions.py` | 核心 | 会话来源契约：`SessionSource` 协议（`list_sessions` / `read_session`）、`SessionPage`、`SessionSummary`、`SessionSourceError`（NOT_FOUND / INVALID_CURSOR / UNSUPPORTED / UNAVAILABLE / TOO_LARGE）、`title_of` | ✅ |
| `session_sources.py` | 核心 | `open_session_source(name, config)`：由命令所属的 Agent 契约（`DriverSpec`）选来源——`app_server` → Codex，`acp` → ACP，`claude` → 转录文件；`bridge_state` 的 Agent（Pi）没有来源；不认识的命令没有来源 | ✅ |
| `codex_sessions.py` | 核心 | Codex 来源：每次调用起一个 `codex app-server`（不登录、不发密钥），经 `thread/list`（官方排序、游标、`cwd` 过滤，两种路径写法都认）与 `thread/read` + `thread/turns/list` 读取，调用结束即停 | ✅ |
| `codex_items.py` | 核心 | Codex 线程条目 → 规范回合：用户消息、助手文本、推理、命令、文件改动、MCP 与动态工具调用、网页搜索 | ✅ |
| `acp_sessions.py` | 核心 | ACP 来源：只在 Agent 在 `initialize` 里同时声明 `session/list` 与 `loadSession` 时才有会话可取；按文件夹找会话，Agent 在中性目录启动，文件夹只作为协议参数传入（不运行项目级工具服务与钩子），`session/load` 的回放即转录 | ✅ |
| `acp_history.py` | 核心 | ACP 回放（`session/update`）→ 规范回合：用户/助手/思考片段、工具调用及其进度更新 | ✅ |
| `claude_sessions.py` | 核心 | Claude Code 来源：按真实目录约定（`projects/<文件夹转写>/<id>.jsonl`）列出；游标是 `<mtime_ns>:<id>` 的键集分页，只读每个文件头部（上限 4 MiB）取标题与目录，读取时才整份解析；子 Agent 文件不当会话 | ✅ |
| `claude_entries.py` | 核心 | Claude Code 条目的防御式读取：`uuid` 链上的活动分支、提示词清洗、时间戳、`cwd` | ✅ |
| `claude_parser.py` | 核心 | Claude Code JSONL 流逐行解析：按 `parentUuid` 链还原活动分支、思考提取、工具调用与结果配对、路径重锚 | ✅ |
| `hermes_parser.py` | 核心 | Hermes Agent v0.20.2 JSON/JSONL 会话流解析、工具调用提取与状态紧凑规约 | ✅ |
| `path_remapper.py` | 辅助 | 宿主机物理绝对路径到沙箱工作区（`/workspace`）的自动重锚替换 | ✅ |
| `tool_compactor.py` | 辅助 | 两阶段工具输出紧凑规约（超阈值首尾保留），防止首轮续聊上下文爆仓 | ✅ |

## 模块依赖

- 内部依赖：`toolkits.acp`（Agent 契约、运行时配置、Codex app-server 连接、ACP 回调与能力记录）；`toolkits.memory.strategies.clean_reducer`（门面再导出）。`toolkits/` 不得导入本包（`runtime/` 可以导入 `toolkits/`）。
- 外部依赖：ACP SDK（可选，仅 `acp_sessions.py` 在调用时懒加载；缺失时来源报 UNAVAILABLE）。

## 边界

- 一个来源**不写**Agent 的存储：读取只读，不改写 CLI 自己的文件，也不创建会话。
- 来源不碰凭据：Codex 不发密钥，ACP 遇到 `auth_required` 报 UNAVAILABLE 而不是"空"或"找不到"。
- 读取有上限：Claude Code 的转录文件要整份读，超过 128 MiB 报 TOO_LARGE，而不是占住宿主内存（本机 3000 个会话里最大的 18 MiB）。
- 官方列表优先于扫目录：只有 Claude Code 读本机转录文件；声明里没有 `list` 的 ACP Agent（如 Gemini）没有可取的会话。
- 会话续接不在这里：来源只给出会话 id 与目录，续接由 `toolkits/acp` 运行时的 `CliSessionRecord` 与工作区比对决定。
