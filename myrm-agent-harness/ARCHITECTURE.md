# Myrm Agent Harness - 架构文档

> **许可**: MIT 开源（见 [LICENSE](LICENSE) 与 `pyproject.toml`）。框架层不与业务逻辑耦合，类似 LangChain，供 `myrm-agent-server` 等业务项目引用。

> 📐 本项目采用分形自文档结构，通过 INPUT/OUTPUT/POS 三元组和文件夹架构文档形成自组织系统。

> 📖 **框架设计原则**：请参考根目录的 [FRAMEWORK_DESIGN_PRINCIPLES.md](FRAMEWORK_DESIGN_PRINCIPLES.md)。  
> 📁 **子目录职责表**：见 [_ARCH.md](_ARCH.md)。

---

## 📑 目录

- [架构概览](#️-架构概览)
- [模块导航](#-模块导航)
- [核心依赖](#-核心依赖)
- [核心依赖关系](#-核心依赖关系)
- [文档导航](#-文档导航)
- [AI 工作流程](#-ai-工作流程)
- [项目状态](#-项目状态)

---

## 🏗️ 架构概览

Myrm Agent Harness 是一个**GUI-first 通用 AI 工作助手运行时框架**（WebUI / Tauri / 云沙箱嵌入），基于 LangChain/LangGraph 构建，提供：

- 完整的技能系统（Skill System），支持**自动技能提炼与补丁进化引擎 (Auto-Skill Extraction & Patching)**，并通过 `SkillFailureEvent` 将运行时技能失败以框架 DTO 非阻塞抛给业务层
- Agent-in-Sandbox 沙箱执行（LocalExecutor，业务层可扩展云端沙箱）
- 智能上下文管理（Filtering/Compression/Summarization），支持**Prompt 记忆快照与绝对预算锁定 (Strict Prompt Budgeting)**
- **三域记忆拓扑与渐进式披露 (Memory Domain Mesh)**：记忆按 User / Assistant / Task 三域九类归属，并带 L0 摘要 / L1 概览 / L2 原文三层详略，`memory_search_tool` 默认返回 L1 概览、按 ID 展开 L2 原文；持久化走 SQLite + Qdrant，检索时按 `graph_max_depth`（默认 2）做多跳图扩展
- Protocol-backed `conversation_search` 历史会话召回（经 `memory_search_tool(corpus=sessions)` 暴露）：框架只处理 DTO、格式化、引用事件，不依赖数据库、Server 或产品身份语义
- **工具冲突闸门 (Tool Conflict Gate)**：每个 Agent 一道先到先得的共享/独占闸门——并发安全的工具互相共享，其余工具（含未声明的）独占运行，写入类调用不会与同一 Agent 的任何其他调用重叠，排队中的写入不会被后到的读取饿死，同一条模型消息里相互冲突的调用按模型给出的顺序开始
- **Myrm-Guard (AI Diagnostic & Self-Healing)**：主动式熔断、错误脱敏、前端一键修复与 Tool Integrity Guard
- **动态重规划纠错引擎 (Dynamic Replan Loop)**：拦截工具执行错误并交由 LLM 自我纠错
- **Harness 引擎参数化 (Engine Parameterization)**：中间件核心参数（如 `max_tool_calls`, `max_replan_attempts`）完全数据化，支持按 Agent 实例动态配置，为未来的 Agentic 自进化奠定基础
- Claude Code 兼容的 Hook 系统
- 高性能存储和缓存系统
- **真正的零阻塞后台守护进程 (Zero-Blocking Background Worker)**：将记忆落盘和复盘任务转移到后台，保证零延迟响应

它的定位是**可复用的单机 Agent 运行时框架**：既可被 `local web` / `tauri` 形态直接嵌入，也可被 `SaaS / enterprise` 的每用户沙箱复用；但它本身**不定义最终产品形态**，也**不承接多租户身份、控制平面编排或 GUI 交互语义**。

**核心特性**：

- **框架-业务分离**：框架层不依赖业务层，通过 [自动化检测与修复](scripts/_ARCH.md) 保护架构完整性；`toolkits/` 禁止 import `agent/`（`tests/architecture/test_toolkits_agent_boundary.py`）；`toolkits/` 禁止 vendor 工具包/浅层 vendor 模块名（`tests/architecture/test_toolkits_vendor_boundary.py`；见 [toolkits/_ARCH.md](src/myrm_agent_harness/toolkits/_ARCH.md)、[TOOL_DESIGN_STRATEGY.md](src/myrm_agent_harness/agent/tool_management/TOOL_DESIGN_STRATEGY.md) §1.2）
- **子智能体预算硬终止 (Subagent Budget Hard-Stop)**：基于 `TokenTracker` 和底层事件转发器实施严格预算审查拦截，杜绝无限自愈或死循环导致用户余额击穿。
- **子智能体跨层异步审批 (Asynchronous Escalation)**：基于 LangGraph 原生 `NodeInterrupt` 的穿透式中断架构，实现自主体级高危操作前端 GUI 拦截。父子双图协同挂起，完全释放服务器并发资源，避免网关强制超时，并保持主对话前缀布局稳定以利于 Prompt Cache 命中。
- **防宕机全双工终端流 (Safe Full-Duplex Terminal)**：从底层 PTY 拦截并流式下发数据，内置 10FPS 节流与 500KB 流量熔断阀门，物理阻绝 SSE 瀑布流 DDOS 攻击导致的浏览器白屏
- **协议驱动**：3 个核心协议（`SandboxExecutor`, `StorageProvider`, `SkillBackend`）
- **性能优先**：智能缓存、异步 I/O、高效算法
- **类型安全**：mypy strict 与 pyright 配置，禁止 `Any` 类型

---

## 📦 模块导航

| 模块       | 路径                                | 职责                                                                                                                                                                                                                               |
| ---------- | ----------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Core 层** | `myrm_agent_harness/core/`         | **框架无关基础能力层**。提供 security（安全检测/审计/防护）、config（LLM 配置）、events（事件类型/流式枚举）、hooks（Hook 类型定义/生命周期事件）、artifacts（工件类型/映射常量）。同时被 `agent/` 和 `toolkits/` 引用，消除二者间的耦合 |
| **Public API** | `myrm_agent_harness/api/`       | **公开 API**。第三方框架与 server 的唯一推荐 import 路径（factory、Protocol、DTO）。详见 [DISTRIBUTION_SYSTEM.md](harness_packaging/DISTRIBUTION_SYSTEM.md) |
| Agent 核心 | `myrm_agent_harness/agent/`         | BaseAgent / SkillAgent 运行时；模块导航见 [agent/_ARCH.md](src/myrm_agent_harness/agent/_ARCH.md) |
| 入站 ACP | `myrm_agent_harness/agent/acp/`    | IDE 经 ACP 驱动 Myrm：协议服务、会话桥、default factory 与 CLI 入口；委派外部 Agent 的 ACP runtime 在 `toolkits/acp/`                                                                                                                                                |
| 后端抽象层 | `myrm_agent_harness/backends/`      | Profile / Secret / Skill 三类存储后端的 Protocol（Skill 另含 Storage 实现，Profile / Secret 的存储实现由宿主提供）；Skill 热重载失效信号持久化于 `MYRM_DATA_DIR/.skill_config_version`（server re-export）；公开扩展点见 `api/protocols`                                                                                                                      |
| 基础设施层 | `myrm_agent_harness/infra/`         | 提供通用机制：消息投递持久化与死信重试（StorageProvider + 弹性机制 + Metrics）、链路追踪、增量状态监控、状态根单一解析入口（`data_dir.py`：所有 Myrm 自有持久化路径由 `resolve_data_dir()` 派生，见 [FRAMEWORK_DESIGN_PRINCIPLES.md](FRAMEWORK_DESIGN_PRINCIPLES.md) §6）                                                                                                                             |
| 运行时层   | `myrm_agent_harness/runtime/`       | 单 Agent **实例守护**（checkpoint、内存压力、doctor、quota）及 `install_guard/` 双 wheel 安装门禁 — 非 Agent 推理循环，非 `toolkits/tasks/` 作业队列                                                                                                                             |
| 功能标志   | `myrm_agent_harness/core/features/` | Feature Flag 引擎，支持功能生命周期管理与运行时动态配置查询                                                                                                                                                                        |
| 诊断自检   | `myrm_agent_harness/observability/diagnostics/` | Diagnostic Protocol — 健康探针、benchmark hook 注册表，暴露各组件“为什么不能工作”的原因                                                                                                                                    |
| 观测监控层 | `myrm_agent_harness/observability/` | 提供全局 Prometheus 监控基建，记录 Agent 运行时关键指标（执行耗时、工具调用、Token 消耗等）                                                                                                                                        |
| 评估测试层 | `myrm_agent_harness/eval/`          | 提供 Agent 行为评估与自动化测试框架，支持并发执行与沙箱原生断言                                                                                                                                                                    |
| 工具包集合 | `myrm_agent_harness/toolkits/`      | **通用工具模块集，不与 Agent 框架耦合，可独立使用**。含 `tasks/` 异步媒体队列（[TASK_QUEUE_SYSTEM.md](src/myrm_agent_harness/toolkits/tasks/TASK_QUEUE_SYSTEM.md)）、`cron/`、`kanban/` 等。`__init__.py` 为通用能力导出入口，`xx_agent_tools.py` 导出 Agent 工具 |
| 工具函数库 | `myrm_agent_harness/utils/`         | 提供通用工具函数（错误处理、日志、文本处理、Token 追踪、URL 工具）                                                                                                                                                                 |
| 测试套件   | `tests/`                            | 单元测试、集成测试、沙箱测试、性能测试；公开 API 冒烟见 `tests/api/`                                                                                                                                               |
| 性能基准   | `benchmarks/`                       | CI 回归基准（startup、boundary）与诊断基准（batch、context archive）；详见 [benchmarks/_ARCH.md](benchmarks/_ARCH.md)                                                                                                                                                                    |
| **分发构建** | `harness_packaging/`              | 分发构建：`codegen.py`、`assemble.py`、core manifest（`directories` SSOT）、Nuitka 编译、release wheel 源码剥离。详见 [DISTRIBUTION_SYSTEM.md](harness_packaging/DISTRIBUTION_SYSTEM.md) |

### 跨层概念映射（一名一义）

顶层记忆法：**toolkits=手 · agent=脑嘴 · runtime=实例守护 · observability=体温计 · infra=水管 · core=字典 · eval=考官**

### Harness 五层落点（代码放哪）

| 层 | 路径 | 职责 |
|----|------|------|
| 地基 | `core/` | 安全/配置/事件类型 — 无领域作业引擎 |
| 插件 | `toolkits/` | 完整能力包，`import` 即可，零 `agent/` 依赖 |
| 大脑 | `agent/` | LLM 回合、会话、流式、HITL、meta_tools |
| 实例守护 | `runtime/` | 单 Agent 实例存活：checkpoint、内存压力、doctor、quota |
| 水管 | `infra/` | pubsub、delivery 等原子设施 |

**一道判断题：** 定义时是否 import `agent/` 或绑定当前会话？是 → `agent/` 或宿主 server；否 → 完整能力包 → `toolkits/`；纯类型 → `core/`/`infra/`；管实例健康 → `runtime/`。异步媒体队列 → `toolkits/tasks/`。

### Job-like 模块选型

| 模块 | 场景 |
|------|------|
| `toolkits/tasks/` | 对话内慢媒体 + `task_id` + 进度卡片 |
| `toolkits/cron/` | 定时 / webhook 自动化 |
| `toolkits/kanban/` | 多任务看板编排 |
| `agent/background_worker/` | Agent 空闲维护（无聊天卡片） |

详见 [TASK_QUEUE_SYSTEM.md](src/myrm_agent_harness/toolkits/tasks/TASK_QUEUE_SYSTEM.md)。

| 当你要… | Import 路径 | 类名 |
|---------|-------------|------|
| Server SSE / 配对 / btw 通知 | `infra.pubsub` | `PubSubBus` |
| 聊天 UI 工具进度条 | `agent.streaming.broadcast` + `EventLogger` → SSE | `ToolCallBroadcaster` / `AgentEventType.TOOL_*` |
| Server / 业务侧工具完成订阅 | `agent.streaming.broadcast` | `ToolBroadcastBus`（订阅 `ToolCallEventData`） |
| Agent 生命周期 hook 事件 | `runtime.events` | `EventBus`（保留，已有 `runtime.` 前缀） |
| Doctor / Prometheus / log trace_id | `observability` | metrics / diagnostics / tracing |
| OTEL 分布式链路 | `infra.tracing` | `get_tracer()` |
| ACP 逐条审批 | `toolkits.acp.types` | `PermissionBroker`（宿主实现，运行时按回合注入） |

同名概念分布在不同层级，职责不同；**不要合并目录**。

| 概念 | 目录 | 职责 |
|------|------|------|
| **Security** | `core/security/` | 框架无关安全原语（path policy、path pattern matching、redact、tool registry、detection/guards、credential vault） |
| | `agent/security/` | Agent 安全引擎（HITL、rate limiter、transcript classifier）；多数模块 re-export `core/security/` |
| **Pub/Sub** | `infra/pubsub/` | Server 业务 SSE pub-sub（`PubSubBus`） |
| **Tool broadcast** | `agent/streaming/broadcast/` | Hook 工具事件：`ToolCallBroadcaster` → EventLogger→SSE（UI）；`ToolBroadcastBus` 供 server 侧订阅 |
| **Events (types)** | `core/events/` | 框架级事件类型与流式枚举（agent/ 与 toolkits/ 共享） |
| | `runtime/events/` | 单实例运行时事件分发与生命周期 |
| **Observability** | `observability/` | 全局 Prometheus metrics + Diagnostic Protocol + ContextVar 日志 trace_id |
| | `observability/tracing/` | stdlib ContextVar 日志关联（trace_id/session_id）；零 OTEL 依赖 |
| | `infra/tracing/` | OpenTelemetry 链路追踪与 tracing metrics |
| | `toolkits/*/observability.py` | 各 toolkit 业务中立操作 DTO（非全局 metrics） |
| **Eval** | `eval/` | Agent 行为评估引擎（Protocol + 断言 + 报告）；Server 实现在 `app/core/eval/` |
| | `tests/eval/` | Harness 单测；非 shipped 产品面 |
| **ACP** | `agent/acp/` | 入站：IDE 驱动 Myrm 的协议服务、会话桥、default factory + `__main__` CLI |
| | `toolkits/acp/` | 出站：委派外部 Agent 的 runtime、drivers、auth、toolchains |

---

## 🔧 核心依赖

### 语言与框架

- **Python**: >= 3.13（见 `pyproject.toml`）
- **LangChain**: 1.x（Agent 框架；下限与上限见 `pyproject.toml`，下限与区间内最新版由 `harness-framework-canary.yml` 在 PR 或手动触发时验证）
- **LangGraph**: 1.x（流程编排；同上）

### 核心库

| 类别         | 库                                | 用途                          |
| ------------ | --------------------------------- | ----------------------------- |
| **类型系统** | Pydantic >= 2.0.0                 | 数据验证和类型定义            |
| **异步 I/O** | aiofiles, httpx, aiosqlite | 文件、网络、SQLite 异步操作   |
| **模型调用** | httpx（自研 `toolkits/llms/transport/`，不加载 provider SDK） | OpenAI / Anthropic / Gemini / Ollama / Bedrock 线协议，嵌入与图像生成请求 |
| **HTML**     | beautifulsoup4, lxml              | 网页剪枝与 DOM 解析           |
| **XML**      | defusedxml                        | RSS / Atom / RDF 条目解析（`toolkits/web_fetch/processing/feed.py`）：拒绝实体声明，防 XXE 与 billion-laughs |
| **域名**     | idna                              | 域名按浏览器拨号时的写法折叠（UTS 46）：出站网址据此得到唯一的规范写法，各层按它判定、拨号点按它发请求，域名列表条目与主机也据此比较 |
| **Checkpoint** | langgraph-checkpoint-sqlite, dill | 会话状态持久化与序列化      |
| **沙箱执行** | 系统沙箱组件 `sandbox-exec`（macOS）/ `bwrap`（Linux）/ AppContainer（Windows）（非 Python 依赖；见 `toolkits/code_execution/EXECUTION_SYSTEM.md`） | 子进程权限收窄                |
| **存储**     | aiofiles                          | 本地文件系统存储              |
| **文件解析** | pdfplumber（core）                | PDF 文本+表格提取（默认安装） |
| **文本编码** | charset-normalizer（core）        | 非 UTF-8 文本（GBK/Big5/Shift-JIS/EUC/cp1252）的编码识别，供文件解析与未声明编码的网页正文共用（`toolkits/file_parsers/text_decoding.py`） |

可选 extras 中的检索/监控/ACP 依赖见下节（`[retrieval]`、`[observability]`、`[acp]`）。Core runtime 依赖 **27** 项（`tests/architecture/test_core_dependencies.py` 锁定）。

### 可选依赖（extras）

- **`[web]`**: curl_cffi（L1 HTTP 抓取与连接固定）, youtube-transcript-api（YouTube 字幕快路径；缺失时 fallback HTML）
- **`[file-parsers]`**: python-docx, openpyxl, python-pptx（Office；pdfplumber + pypdfium2 由 core / pdfplumber 传递依赖）
- **`[retrieval]`**: langchain-text-splitters, numpy, jieba, rank-bm25, tenacity（代码分块 + 云 embedding 重试）
- **`[acp]`**: agent-client-protocol（`toolkits/acp` 委派外部 Agent + `agent/acp` 入站 ACP Server）
- **`[bedrock]`**: botocore（Bedrock 请求用 AWS 凭证链签名；只用 Bedrock API Key 时不需要）
- **`[browser]`**: patchright, camoufox（仅 Python 包；约 1.2 GB 的 Camoufox 浏览器构建需另行 `camoufox fetch` 安装，见 `toolkits/browser/pool/camoufox_availability.py`）, orjson（浏览器自动化与会话持久化 JSON）
- **`[observability]`**: prometheus-client, opentelemetry-sdk, opentelemetry-exporter-otlp-proto-grpc, opentelemetry-exporter-otlp-proto-http, openinference-instrumentation-langchain（Prometheus 指标 + Phoenix / OTLP 追踪，OTLP 支持 HTTP/protobuf 与 gRPC）
- **`[compiled-core]`** / **`[compiled-core-musl]`**: 平台 native 扩展 wheel（8 平台，见 `harness_packaging/DISTRIBUTION_SYSTEM.md`）
- **`[all]`**: 包含上述全部 extras（含 `[web]`）
- **S3 / ripgrep**: 由业务层或运行时可选接入

---

## 🔗 核心依赖关系

### 层次依赖（纵向）

```
SkillAgent (技能 Agent)
  ↓ 继承
BaseAgent (基础 Agent)
  ↓ 编排
├─ runtime/ (单 Agent 实例基础设施 — 见 runtime/_ARCH.md)
│   ├─ checkpointing/ (LangGraph checkpointer 工厂)
│   ├─ context/ (上下文归档、清理、offload、实例指标)
│   ├─ events/ (实例级 EventBus)
│   ├─ maintenance/ (自适应维护调度)
│   ├─ quota/ (存储配额)
│   ├─ cognitive_clock/ (协作式暂停信号)
│   ├─ paths/ (执行路径 SSOT、读取追踪、压缩)
│   ├─ survival/ (内存压力、资源监控、启动计时)
│   ├─ diagnostics/ (Doctor、合规自检)
│   ├─ install_guard/ (双 wheel 安装就绪)
│   └─ deps/ (可选依赖懒安装)
│
├─ context_management/ (上下文工程)
│   ├─ ContextPipeline (上下文管道)
│   ├─ strategies/ (过滤/压缩/摘要策略)
│   └─ tracking/ (压缩、归档、恢复 outcome 与读取成本指标)
│
├─ hooks/ (Hook 系统)
│   └─ HookMiddleware (生命周期钩子)
│
├─ file_snapshot/ (文件快照)
│   ├─ FileSnapshotProtocol (快照协议)
│   ├─ LocalFileSnapshotStore (本地文件快照存储)
│   └─ ShadowGitSnapshotStore (影子 Git 快照存储)
│
├─ middlewares/ (中间件)
│   ├─ ContextPipelineMiddleware (上下文管道)
│   ├─ ApprovalEvaluationMiddleware (工具调用评估，只评估一次)
│   ├─ ToolApprovalMiddleware (工具审批：向用户发问并落地决策)
│   ├─ path_pin_guard (文件调用执行前复核：仍打开判定时的文件，否则不执行)
│   └─ SecurityGuardrailMiddleware (安全护栏)
│
├─ goals/ (目标引擎与状态机)
│   ├─ GoalManager (目标生命周期)
│   ├─ GoalStorage (持久化)
│   └─ check_continuation (续跑检查)
│
├─ meta_tools/ (Agent 元工具)
│   ├─ bash/ (Bash 执行)
│   ├─ file_ops/ (文件操作)
│   └─ skills/ (技能发现/搜索/选择)
│
├─ skills/ (技能系统)
│   ├─ SkillLoader (技能加载)
│   └─ mcp/ (MCP 集成)
│
└─ security/ (安全系统 — re-export from core/security)
    ├─ ContentBoundary (内容边界)
    ├─ LeakDetector (泄露检测)
    └─ PromptGuard (注入防护)
```

### 协议依赖（横向）

```
Agent 层
  ↓ 依赖协议
├─ CodeExecutor (toolkits.code_execution)
│   └─ 实现：LocalExecutor（内置）
│
├─ StorageProvider (toolkits.storage)
│   └─ 实现：LocalStorageBackend
│
└─ SkillBackend (backends.skills)
    └─ 实现：LocalSkillBackend, StorageSkillBackend, CompositeSkillBackend
```

### 模块依赖（整体）

```
core/ (框架无关基础层 — 被 agent/ 和 toolkits/ 共享)
  ├─ security/   (安全类型、检测、防护、审计)
  ├─ config/     (LLMConfig 等通用配置)
  ├─ events/     (AgentEventType、流式事件定义)
  ├─ hooks/      (HookEvent、HookResult 等类型定义)
  └─ artifacts/  (ArtifactType、扩展名映射常量)

agent/ (运行时核心层)
  ↓ 依赖 core/ + 下列模块
├─ backends/ (抽象层)
├─ toolkits/ (工具层 — 仅依赖 core/，不依赖 agent/)
│   ├─ code_execution/ (沙箱代码执行)
│   ├─ storage/ (存储)
│   ├─ tasks/ (异步作业队列 — SQLiteTaskStore)
│   ├─ web_search/ (网页搜索)
│   ├─ web_fetch/ (网页抓取)
│   ├─ retriever/ (检索系统)
│   ├─ browser/ (浏览器自动化)
│   ├─ computer_use/ (Semantic Desktop Control — AX @dref + vision fallback)
│   ├─ mcp/ (MCP 集成)
│   ├─ cron/ (定时任务)
│   ├─ kanban/ (多任务看板)
│   ├─ memory/ (记忆系统)
│   └─ llms/ (LLM 管理 — 自研模型传输层 transport、模型目录、聊天适配器、错误分类、降级与路由)
└─ utils/ (基础层)
```

---

## 📋 文档导航

### 项目文档

- [README.md](README.md) - 项目说明、快速开始、API 使用指南、安装说明

### 技术方案文档（L2 索引）

| 文档 | 模块 |
|------|------|
| [MEMORY_SYSTEM.md](src/myrm_agent_harness/toolkits/memory/MEMORY_SYSTEM.md) | 记忆系统 |
| [BROWSER_SYSTEM.md](src/myrm_agent_harness/toolkits/browser/BROWSER_SYSTEM.md) | 浏览器自动化 |
| [DESKTOP_SYSTEM.md](src/myrm_agent_harness/toolkits/computer_use/DESKTOP_SYSTEM.md) | Semantic Desktop Control |
| [EXECUTION_SYSTEM.md](src/myrm_agent_harness/toolkits/code_execution/EXECUTION_SYSTEM.md) | 沙箱代码执行 · **PTC 家族 SSOT**（MCP PTC + DW PTC） |
| [STORAGE_SYSTEM.md](src/myrm_agent_harness/toolkits/storage/STORAGE_SYSTEM.md) | 存储系统 |
| [RETRIEVER_SYSTEM.md](src/myrm_agent_harness/toolkits/retriever/RETRIEVER_SYSTEM.md) | 检索系统 |
| [CONTEXT_BUNDLE_SYSTEM.md](src/myrm_agent_harness/toolkits/context_bundle/CONTEXT_BUNDLE_SYSTEM.md) | ContextBundle |
| [COMMITMENT_SYSTEM.md](src/myrm_agent_harness/toolkits/memory/proactive/COMMITMENT_SYSTEM.md) | Proactive follow-up tracking |
| [TASK_QUEUE_SYSTEM.md](src/myrm_agent_harness/toolkits/tasks/TASK_QUEUE_SYSTEM.md) | 异步作业队列（异步入图等） |
| [SKILL_SYSTEM.md](src/myrm_agent_harness/agent/skills/SKILL_SYSTEM.md) | 技能系统 |
| [META_TOOLS_SYSTEM.md](src/myrm_agent_harness/agent/meta_tools/META_TOOLS_SYSTEM.md) | Agent 元工具层 |
| [SUB_AGENT_SYSTEM.md](src/myrm_agent_harness/agent/sub_agents/SUB_AGENT_SYSTEM.md) | 子智能体 |
| [CONTEXT_MANAGEMENT_SYSTEM.md](src/myrm_agent_harness/agent/context_management/CONTEXT_MANAGEMENT_SYSTEM.md) | 上下文管道实现 |
| [MIDDLEWARE_SYSTEM.md](src/myrm_agent_harness/agent/middlewares/MIDDLEWARE_SYSTEM.md) | 中间件栈 |
| [STREAMING_SYSTEM.md](src/myrm_agent_harness/agent/streaming/STREAMING_SYSTEM.md) | 流式事件管道 |
| [GOAL_SYSTEM.md](src/myrm_agent_harness/agent/goals/GOAL_SYSTEM.md) | 目标系统 |
| [ERROR_SYSTEM.md](src/myrm_agent_harness/agent/errors/ERROR_SYSTEM.md) | 错误系统 |
| [HITL_SYSTEM.md](src/myrm_agent_harness/agent/security/HITL_SYSTEM.md) | HITL 审批 |
| [SECURITY_SYSTEM.md](src/myrm_agent_harness/agent/security/SECURITY_SYSTEM.md) | Agent 安全引擎 |
| [CONTEXT_ENGINEERING.md](src/myrm_agent_harness/agent/context_management/CONTEXT_ENGINEERING.md) | 上下文工程（行业理论） |
| [PROMPT_CACHE_PLACEMENT.md](docs/PROMPT_CACHE_PLACEMENT.md) | Prompt Cache 动态内容放置 SSOT |
| [PROMPT_CACHE_PRACTICE.md](src/myrm_agent_harness/agent/context_management/PROMPT_CACHE_PRACTICE.md) | Prompt Cache 框架实现实践 |
| [ACP_SYSTEM.md](src/myrm_agent_harness/toolkits/acp/ACP_SYSTEM.md) | ACP 协议 |
| [TRACE_STORAGE_SYSTEM.md](src/myrm_agent_harness/infra/tracing/TRACE_STORAGE_SYSTEM.md) | Trace 存储 |
| [DISTRIBUTION_SYSTEM.md](harness_packaging/DISTRIBUTION_SYSTEM.md) | 分发构建 |
| [EVENT_LOG_SYSTEM.md](src/myrm_agent_harness/agent/event_log/EVENT_LOG_SYSTEM.md) | 事件日志 |
| [DYNAMIC_WORKFLOW_SYSTEM.md](src/myrm_agent_harness/agent/dynamic_workflow/DYNAMIC_WORKFLOW_SYSTEM.md) | 动态工作流 |
| [TOOL_MANAGEMENT_SYSTEM.md](src/myrm_agent_harness/agent/tool_management/TOOL_MANAGEMENT_SYSTEM.md) | 工具管理 |
| [TOOL_DESIGN_STRATEGY.md](src/myrm_agent_harness/agent/tool_management/TOOL_DESIGN_STRATEGY.md) | 工具设计策略 |

> 命名后缀 `*_SYSTEM.md` / `*_DESIGN.md` / `*_STRATEGY.md` 均属 L2；新文档优先 `*_SYSTEM.md`。

### 公开 API 与 SDK 入口

- **PyPI 稳定契约**：`from myrm_agent_harness.api import ...`（factory、Protocol、DTO）；集成 hook 见 `api.hooks`，skill 元数据见 `api.skills`
- **SDK 便利层**：`myrm_agent_harness.client.AgentClient` — 简化配置，**不**保证与 release wheel 公开面同步

### 模块架构文档

各模块 `_ARCH.md` 描述文件清单与职责。跨模块技术方案见 `xxx_SYSTEM.md` / `xxx_DESIGN.md`。

---

## 🔄 AI 工作流程

当你进行任何代码分析或修改时，必须遵循以下顺序：

### 阅读顺序（自顶向下）

1. **先阅读 ARCHITECTURE.md** — 理解项目整体架构、模块划分和架构约束
2. **（可选）阅读相关的 xxx_SYSTEM.md** — 如果涉及跨模块的技术方案，阅读对应的技术方案文档
3. **再阅读目标模块的 `_ARCH.md`** — 理解模块文件清单、职责和依赖
4. **再阅读目标文件的头部注释** — 理解 INPUT / OUTPUT / POS

### 更新顺序（自底向上）

当你修改代码时，**必须**按以下顺序更新文档：

1. **修改代码文件**
2. **更新文件头的 I/O/P 注释**（如果依赖或输出变化）
3. **更新目标模块的 `_ARCH.md`**（如果文件新增/删除/职责变化）
4. **更新相关的 `*_SYSTEM.md` / `*_DESIGN.md`**（如果设计/职责变化）
5. **更新技术方案文档 `xxx_SYSTEM.md`**（如果技术方案变化）
6. **更新本文档 `ARCHITECTURE.md`**（如果顶层架构变化）

### 编码原则

**INPUT 必须引用 POS**：

- ✅ 正确：`module_x::ClassName (POS: 数据库连接管理器)`
- ❌ 错误：`module_x::ClassName` 或 `依赖 module_x.py`

**OUTPUT 必须说明能力**：

- ✅ 正确：`DatabaseClient: 提供数据库连接和查询能力`
- ❌ 错误：`DatabaseClient`

**POS 必须清晰**：

- ✅ 正确：`数据库客户端。为业务层提供统一数据库访问接口。`
- ❌ 错误：`处理数据库`

**连锁更新**：当 POS 改变时，必须检查所有引用该 POS 的 INPUT，如果不一致必须更新引用。

### 实际示例

假设有两个文件：`user_service.py` 和 `user_repo.py`

**user_repo.py**：

```python
"""
[INPUT]
无外部依赖

[OUTPUT]
UserRepository: 提供用户 CRUD 操作

[POS]
用户数据访问层。负责用户数据的增删改查操作。
"""
class UserRepository:
    ...
```

**user_service.py**：

```python
"""
[INPUT]
user_repo::UserRepository (POS: 用户数据访问层。负责用户数据的增删改查操作。)

[OUTPUT]
UserService: 用户业务逻辑服务

[POS]
用户服务层。封装注册、登录、信息更新等业务逻辑。
"""
class UserService:
    def __init__(self, repo: UserRepository):
        ...
```

**语义链接**：`user_service.py` 的 INPUT 直接引用了 `user_repo.py` 的 POS，形成语义网络。

**自愈触发**：如果 `user_repo.py` 的 POS 从"用户数据访问层"改为"用户持久化层"，AI 必须同步更新 `user_service.py` 的 INPUT 引用。

---

## 📊 项目状态

### 范围与验证

- **代码**：以 `myrm_agent_harness/` 与 `tests/` 为真源；模块职责见各目录的 `*_SYSTEM.md` / `*_DESIGN.md` 技术方案文档。
- **测试**：默认 `pytest`（串行 + 安全 marker 过滤，见 `tests/_ARCH.md`）；覆盖率策略见 `pyproject.toml` 的 `[tool.coverage.*]`；CI 见 `myrm-agent/.github/workflows/harness-test.yml`。
- **性能**：对外宣称延迟、吞吐或加速比时，须附带可复现命令、环境与数据。

### 关键运行时机制

#### 场景化并发编队与 JIT 架构 (agent/meta_tools/spawn_subagent)

**Prompt Cache 静态免疫保护**：

- 前缀稳定：切换 JIT 虚拟阵容不改变 Tool Schema 与 System Prompt，阵容差异只出现在 User Message 尾部，阵容切换本身不会破坏前缀缓存
- 实现机制：Tool Schema 彻底静态化，动态名册以 User Message 尾缀 XML 隐式注入
- 命中率度量：以服务商返回的 usage（`cache_read_input_tokens`）为准，见 `docs/PROMPT_CACHE_PLACEMENT.md`

**大并发委派限流防崩**：

- 在途上限：每个父 Agent 在途的子 Agent（排队中与运行中合计）受 `max_children_per_agent`（默认 10，`agent/sub_agents/budget_scaling/types.py`）限制；超过的委派得到可重试的失败回执，同参数的下一次调用照常受理，模型一轮发出的委派不会被截断
- 并发收束：`SubagentManager` 以 `asyncio.Semaphore`（默认 5，`agent/sub_agents/manager.py`）限制同时运行的子 Agent 数，多出的排队等槽位，排队的时间不计入 `timeout_seconds`

#### LLM降级管理（toolkits/llms/fallback）

**ManagedLLM集成**：

- 透明集成：对LangChain/LangGraph完全透明
- 多级降级：支持>2个模型的降级链（FallbackModel dataclass配置）
- 自动降级：主模型失败时自动切换到备用模型
- 冷却期管理：可配置（默认30s-60s，根据错误类型）
- 自动恢复：错误驱动探测机制自动恢复到主模型

**可配置探测策略（ProbeConfig）**：

- cooldown_ms：冷却期时长（默认30000ms）
- probe_interval_ms：探测间隔（默认5000ms）
- max_probe_attempts：最大探测次数（默认10次）
- global_throttle_ms：全局探测限流（默认60000ms）
- 预设配置：default、aggressive、conservative、balanced
- 验证机制：自动检查参数有效性

**降级与恢复事件通知**：

- FailoverEvent：完整的降级事件数据
  - 基础信息：from_model、to_model、reason、error_message
  - 扩展上下文：session_id、request_id、available_candidates、scenario
- RecoveryEvent：完整的恢复事件数据
  - model：恢复的模型名称
  - downtime_ms：故障持续时长
  - probe_count：恢复前的探测次数
  - was_in_cooldown：是否处于冷却期
- 使用场景：用户实时通知、运营监控、故障追踪、恢复分析

**丰富化运营指标（OpenTelemetry）**：

- model_fallback_failover_total：降级次数（维度：from_model、to_model、reason）
- model_fallback_recovery_total：恢复次数（按模型）
- model_fallback_recovery_duration_ms：故障持续时长分布
- model_fallback_probe_success_rate：探测成功率
- 支持运营分析：故障模式、恢复时长、模型可用性、成本归因

**ModelMetrics缓存**：

- 缓存效果：0.835ms / 10000次
- 平均耗时：0.083μs/次
- 性能提升：避免重复对象创建，提升场景选择性能

### Fractal Self-Documentation System (四层文档体系)

| Layer | File                                     | Scope                                                 | Update Trigger             |
| ----- | ---------------------------------------- | ----------------------------------------------------- | -------------------------- |
| L1    | `ARCHITECTURE.md`                        | System-wide architecture, module map, constraints     | Major architecture changes |
| L2    | `xxx_SYSTEM.md` / `xxx_DESIGN.md`        | Cross-module technical designs (e.g. MEMORY, BROWSER) | Technical design changes   |
| L3    | `_ARCH.md`                               | Per-module file index, responsibilities, dependencies | File add/delete/rename     |
| L4    | File header `[INPUT] / [OUTPUT] / [POS]` | Single-file contract — inputs, outputs, positioning   | Any code change            |

- **Semantic network**: INPUT references POS, forming a self-healing dependency graph.
- **Module docs**: `_ARCH.md` replaces README.md at module level. No module-level README files.
- **CI gate**: `scripts/check_fractal_docs.py` + `scripts/validate_arch_inventory.py` — fractal `_ARCH.md` coverage, `[INPUT]` header references that must name a module that exists (no baseline: repoint the line, or delete it once the dependency is gone), and file-table vs disk `.py` consistency (pre-commit + `myrm-agent/.github/workflows/harness-boundary.yml`). Pure data/config directories (JSON/YAML/SQL only) are excluded. Slow wheel packaging tests run in the `distribution-packaging-slow` CI job.

---

## 🎯 文档系统目标

让代码、文档和架构形成一个**自指、自愈、自组织的分形系统**：

- **自指**：每个文档都声明"一旦我所描述的内容变化，请更新我"
- **自愈**：POS 变化时，所有引用该 POS 的 INPUT 必须同步更新
- **自组织**：通过 INPUT/OUTPUT/POS 三元组形成语义网络，局部影响整体，整体影响局部

### 核心信念

> **文档是地图，代码是证据。**
>
> 文件名 ≠ 内容，目录结构 ≠ 结论。
>
> 所有结论必须包含：[文件:行号]

### 文档系统与代码质量

分形自文档系统不仅是文档工具，更是**代码质量保障机制**：

1. **强制模块化**：每个文件必须有清晰的 POS，促使开发者思考单一职责
2. **显式依赖**：INPUT 必须引用 POS，使依赖关系显式化，避免隐式耦合
3. **接口契约**：OUTPUT 声明对外能力，形成清晰的接口契约
4. **影响分析**：通过 INPUT/POS 链接快速定位变更影响范围
5. **变更影响分析**：借助 INPUT/POS 链接定位依赖面，配合评审与测试降低回归风险
6. **自动化门禁**：`check_fractal_docs.py`（目录 `_ARCH.md` 覆盖 + 文件头 `[INPUT]` 引用须指向真实存在的模块，无白名单）+ `boundary_check.py` + `validate_arch_inventory.py`（`_ARCH.md` 文件表 vs 磁盘 `.py`）+ `check_file_line_limit.py`（单文件行数 + `file_line_baseline.txt` grandfather）+ `check_import_resolvability.py`（每条一方 import 须指向真实存在的模块与名字，无白名单）+ `test_core_dependencies.py`（core 24 项与 uv.lock 严格对齐）在 pre-commit 与 CI 阻断文档/层边界/依赖分层回归；inventory scope 为 `src/myrm_agent_harness/` 全包；wheel 打包慢测在 `distribution-packaging-slow` job（`-m "architecture and slow"`）

**File line grandfather（`scripts/file_line_baseline.txt`）**：

- **新文件**：`src/myrm_agent_harness/**/*.py` 默认不得超过 **500 行**（`check_file_line_limit.py --max-lines 500`）。
- **legacy 大文件**：登记在 baseline 中的路径允许超过 500 行，但行数**不得超过 baseline 登记值**（只许瘦不许胖）。
- **拆分后**：文件降至 500 行以下时，从 baseline **移除**该条目，回归常态规则。
- **目的**：避免一次性拆光 100+ legacy 文件的巨大 PR；同时禁止屎山继续膨胀，改动时渐进还债。

**实践约定**：

- 单文件体量过大时优先拆分模块，保持可读性与可测性
- 依赖关系通过文档链接显式化，避免隐式耦合
- 文档与代码变更应在同一变更集中审阅

---

**⭐ 这是一个活文档，随着代码演化而演化。请严格遵守更新规则，保持文档和代码的一致性。**
