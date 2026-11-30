# Myrm Agent Harness

**生产级 Agent 框架** - 基于 LangChain 构建，提供高级技能系统、MCP 集成和生产就绪的沙箱执行。

> **许可**: MIT 开源（见 [LICENSE](LICENSE) 与 `pyproject.toml`）。框架层不与业务逻辑耦合，类似 LangChain 定位，供 `myrm-agent-server` 等业务项目引用。  
> **定位**: GUI-first 通用 AI 工作助手运行时框架（与 LangChain / LangGraph 同属框架层），面向 WebUI / 桌面端 / 云沙箱嵌入；**不是** CLI 产品或专业编码 IDE。技能系统、MCP、沙箱、记忆与工件等能力按模块可选启用。  
> **版本**: 以 `pyproject.toml` 中 `version` 为准。  
> **验证**: 运行 `pytest tests/` 查看当前测试状态；性能结论以可复现实验（如 `tests/performance`）为准，本文档不承诺固定加速比。

---

## 📑 目录

- [核心特性](#-核心特性)
- [安装](#安装)
- [快速开始](#快速开始)
- [架构概览](#️-架构概览)
- [核心协议](#核心协议仅-3-个)
- [1.0.0 新特性](#-100-新特性)
- [文档导航](#-文档导航)
- [设计原则](#-设计原则)
- [项目状态](#-项目状态)
- [贡献指南](#-贡献指南)

---

## ✨ 核心特性

### 核心能力
- ✅ **完整 LangChain 兼容**：全面支持 `astream()`, `ainvoke()`, `abatch()`
- ✅ **高级技能系统**：渐进式披露、MCP 集成、基于文件的技能
- ✅ **LLM-Wiki Knowledge Base**：Karpathy 架构，LLM 作为编译器维护结构化 Markdown Wiki（见 Wiki Toolkit）
- ✅ **生产就绪代码执行**：Agent-in-Sandbox 模式（LocalExecutor）
- ✅ **统一路径解析**：`WorkspacePathResolver` 实现本地 ↔ 容器路径一致性转换
- ✅ **Claude Code 兼容**：完整支持 Hooks、allowed-tools 和技能生命周期
- ✅ **独立工具设计**：专用工具（Read/Write/Edit/Glob/Grep）；若系统安装 `ripgrep`，文件搜索可走外部实现

### 架构亮点
- ✅ **框架-业务分离**：纯框架层，零业务逻辑（[自动化检测与修复](scripts/_ARCH.md)）
- ✅ **智能缓存系统**：文件缓存与 LRU 等策略（行为依赖负载与配置）
- ✅ **多沙箱承载**：harness 只提供 `LocalExecutor`；Docker / Docker+gVisor、Fly.io 由 `myrm-control-plane` 承载
- ✅ **类型安全**：包内代码以严格类型约束为目标（见 `pyproject` / `mypy` 配置）
- ✅ **测试**：`tests/` 下单元、集成与性能等用例；以本地 `pytest` 结果为准
- ✅ **分形自文档**：自组织、自愈的四层文档系统

---

## ⚠️ 重要：框架边界

> **单实例设计**：每个 Agent 实例为单用户服务。多用户场景请创建多个实例（多进程/容器）。

### 框架不做什么

| 特性 | 说明 |
|-----|------|
| ❌ **用户身份感知** | 框架不知道"谁"在使用，无 `user_id` 概念 |
| ❌ **多租户管理** | 隔离由业务层负责（多进程/容器/prefix注入） |
| ❌ **跨用户并发** | 单实例设计，并发靠横向扩展（创建多个实例） |
| ❌ **Agent 配置隐式读环境变量** | `LLMConfig`、`AgentConfig` 等运行时配置通过 API 显式传入，框架不会隐式读取环境变量；`LLMConfig.from_env()`（读取 `MYRM_*`）是调用方显式调用的辅助方法 |
| ✅ **基础设施 opt-in env** | 存储路径（`MYRM_DATA_DIR`）、诊断 i18n 目录（`MYRM_LOCALES_DIR`）、统一网关（`MYRM_GATEWAY_*`）、诊断探针等基础设施允许可选环境变量 |

### 错误 vs 正确用法

```python
# ❌ 错误：一个实例处理多个用户
agent = await create_skill_agent(spec, llm_config=llm_config)
async for event in agent.run(user_a_message):  # 数据泄露风险！
    ...
async for event in agent.run(user_b_message):
    ...

# ✅ 正确：每个用户独立实例（业务层为每个实例注入各自隔离的 storage_backend）
agent_a = await create_skill_agent(spec_a, llm_config=llm_config, storage_backend=storage_a)
agent_b = await create_skill_agent(spec_b, llm_config=llm_config, storage_backend=storage_b)
async for event in agent_a.run(user_a_message):
    ...
async for event in agent_b.run(user_b_message):
    ...
```

**详见**：[FRAMEWORK_DESIGN_PRINCIPLES.md](./FRAMEWORK_DESIGN_PRINCIPLES.md)

---

## 安装

```bash
pip install myrm-agent-harness

# 安装可选能力（浏览器、检索、网页抓取、文件解析等）
pip install "myrm-agent-harness[browser,retrieval,web,file-parsers]"

# 🚀 可选：安装 ripgrep，由工具层在可用时优先走 ripgrep 实现
# macOS
brew install ripgrep

# Ubuntu/Debian
apt-get install ripgrep

# Windows
choco install ripgrep

# 系统会自动使用 ripgrep（如果可用），否则回退到内置实现
```

## 快速开始

### 简单示例（开箱即用）

```python
from myrm_agent_harness.api import AgentRuntimeSpec, LLMConfig, create_skill_agent

# AgentRuntimeSpec 是创建与运行 Agent 的唯一规格（agent_id / name / system_prompt 必填）
spec = AgentRuntimeSpec(agent_id=None, name="assistant", system_prompt="You are a helpful assistant.")

# Just provide config - no need to know about ChatOpenAI or BaseChatModel!
agent = await create_skill_agent(
    spec,
    llm_config=LLMConfig(
        model="gpt-4",
        api_key="sk-...",
    ),
)

# Run agent
async for event in agent.run("Hello, how are you?"):
    print(event)
```

以下示例复用上面的 `spec`。

### 从环境变量创建

```python
# 设置环境变量：
# export MYRM_MODEL_NAME="gpt-4"
# export MYRM_API_KEY="sk-..."

agent = await create_skill_agent(
    spec,
    llm_config=LLMConfig.from_env(),
)
```

### 使用技能后端

```python
from myrm_agent_harness.backends.skills import LocalSkillBackend

# 创建技能后端（业务层）
skill_backend = LocalSkillBackend("./skills")

agent = await create_skill_agent(
    spec,
    llm_config=LLMConfig(model="gpt-4", api_key="sk-..."),
    skill_backend=skill_backend,  # 动态技能加载
)
```

### 高级：自定义上下文管理

```python
from myrm_agent_harness.agent.middlewares import create_context_pipeline_middleware
from langchain_openai import ChatOpenAI

# 使用更便宜的 LLM 进行上下文管理（过滤/压缩/摘要）
cheap_llm = ChatOpenAI(model="gpt-3.5-turbo", api_key="sk-...")
context_middleware = create_context_pipeline_middleware(
    llm=cheap_llm,
    compress_min_save=5000,  # 自定义配置
    keep_recent_calls=5,
)

# 创建带自定义中间件的 Agent
agent = await create_skill_agent(
    spec,
    llm_config=LLMConfig(model="gpt-4", api_key="sk-..."),
    middlewares=[context_middleware],  # 完全控制
)
```

### 使用业务工具

```python
from myrm_agent_harness.toolkits.web_search.web_search_agent_tools import create_web_search_tool
from myrm_agent_harness.agent.meta_tools.progress.todo_write_tool import create_todo_write_tool

# 业务层创建工具
tools = [
    create_web_search_tool(your_search_config),
    create_todo_write_tool(workspace_root="/path/to/workspace"),
]

agent = await create_skill_agent(
    spec,
    llm_config=LLMConfig(model="gpt-4", api_key="sk-..."),
    tools=tools,  # 传入业务工具
)
```

### 使用 Wiki Knowledge Base (LLM-Wiki)

```python
from langchain_openai import ChatOpenAI
from myrm_agent_harness.toolkits.wiki import (
    WikiStructure, WikiCompiler, WikiQueryEngine, WikiLinter,
    create_wiki_tools, WikiConfig,
)

# Setup
llm = ChatOpenAI(model="gpt-4")
structure = WikiStructure(base_dir="./my-wiki")
config = WikiConfig(
    parallel_compilation=True,  # compile pages concurrently
    auto_archive_enabled=True,
)

# Initialize components
compiler = WikiCompiler(llm, structure, config)
query_engine = WikiQueryEngine(llm, structure, config)
linter = WikiLinter(llm, structure, config)

# Create tools for Agent (4 tools: ingest, compile, query, maintain)
wiki_tools = create_wiki_tools(compiler, query_engine, linter, structure)

# Use with Agent
agent = await create_skill_agent(
    spec,
    llm_config=LLMConfig(model="gpt-4", api_key="sk-..."),
    tools=wiki_tools,  # Agent can now use wiki knowledge base!
)

# Direct API usage (without Agent)
from myrm_agent_harness.toolkits.wiki import CompileResult

# Ingest documents
structure.get_raw_file_path("doc.md").write_text("# My Document\n\n...")

# Compile into wiki
result: CompileResult = await compiler.compile_all()
print(f"Generated {result.articles_generated} articles from {result.concepts_count} concepts")

# Query wiki
answer = await query_engine.query("What is X?")
print(answer.answer)

# Maintain wiki health
lint_result = await linter.lint_and_maintain()
print(f"Fixed {lint_result.issues_fixed} issues")
```

📘 **详细文档**: Wiki Toolkit Architecture

### 高级：配置并行工具调用

通过 `AgentRuntimeSpec.engine_params["enable_parallel_tool_calls"]` 配置：

```python
# 显式启用并行工具调用
spec = AgentRuntimeSpec(
    agent_id=None,
    name="assistant",
    system_prompt=None,
    engine_params={"enable_parallel_tool_calls": True},
)
agent = await create_skill_agent(spec, llm_config=LLMConfig(model="gpt-4", api_key="sk-..."))

# 显式禁用并行工具调用：engine_params={"enable_parallel_tool_calls": False}
```

- `True`：允许模型在一轮里发出多个独立工具调用（降低延迟）
- `False`：模型每轮至多发出一个工具调用
- 未设置 / `None`（默认）：使用 LLM 提供商的默认值

该设定随每次带工具的模型调用发给提供商（`parallel_tool_calls`）；是否并发执行同一轮的多个调用，由工具冲突闸门按工具的并发安全性决定，与此开关无关；相互冲突（至少一个不并发安全）的调用按模型给出的顺序依次开始。

### 直接使用 SkillAgent（完全控制）

```python
from myrm_agent_harness.api import SkillAgent, AgentRuntimeConfig
from langchain_openai import ChatOpenAI

# 创建 LLM
llm = ChatOpenAI(model="gpt-4", api_key="sk-...")

# 创建完全控制的 Agent
agent = SkillAgent(
    llm=llm,
    skill_backend=skill_backend,  # 可选
    tools=tools,                   # 可选
    middlewares=middlewares,       # 可选
    system_prompt="You are a helpful assistant.",
    config=AgentRuntimeConfig(
        recursion_limit=50,
        timeout_seconds=300,
    ),
)
```

### 委托任务给外部编码 Agent

宿主可以把一轮对话交给已安装的外部 Agent（Claude Code、Codex、Gemini CLI、Qwen Code，或任何说 ACP 的 Agent），流式收到它的回答，并用自己的权限策略决定它的每一次改文件与跑命令。公开入口只有 `myrm_agent_harness.api.delegation`。Gemini、Qwen 与其它 ACP Agent 需要 `pip install "myrm-agent-harness[acp]"`；Claude Code 与 Codex 各走自己的原生接口，不需要这个 extra。

<!-- fresh-install-smoke: runs this example -->
```python
import asyncio
from collections.abc import AsyncIterator

from myrm_agent_harness.api.delegation import (
    ClientIdentity,
    PermissionRequest,
    PermissionVerdict,
    RuntimeConfig,
    RuntimeEventType,
    RuntimePool,
)


class ReadOnlyBroker:
    """宿主自己的权限策略：Agent 可以查看，它每一次要改文件或跑命令都被拒绝。"""

    async def decide(self, request: PermissionRequest) -> PermissionVerdict:
        if request.kind in {"read", "search"}:
            return PermissionVerdict(allowed=True)
        return PermissionVerdict(allowed=False, message="This host only lets the agent read.")


async def delegate(
    command: str, args: list[str], prompt: str, workspace: str, ask_mode: str | None = None
) -> AsyncIterator[str]:
    """在绝对路径 ``workspace`` 里让 ``command`` 启动的 Agent 跑一回合，边收边交出它的回答。"""
    pool = RuntimePool(max_concurrent=1)
    pool.register(
        "agent",
        RuntimeConfig(
            backend_type="acp",
            command=command,
            args=args,
            client=ClientIdentity(name="my-host", title="My Host", version="1.0.0"),
            ask_mode=ask_mode,
        ),
    )
    try:
        async for event in pool.run_turn(
            "agent", prompt, session_id="demo", workspace=workspace, permissions=ReadOnlyBroker()
        ):
            if event.type == RuntimeEventType.TEXT_DELTA:
                yield str(event.data["content"])
    finally:
        await pool.close_all()


async def main() -> None:
    # "claude"、"codex"、"gemini"、"qwen" 是框架认识的 Agent，不用声明 ask_mode；其它说 ACP 的命令同样可用：
    # args 填它的启动参数，ask_mode 填它会先询问宿主的那个会话模式的名字（见下）。
    async for text in delegate("gemini", [], "Summarize this repository.", "/absolute/path/to/repo"):
        print(text, end="", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
```

默认的 `safe` 模式靠 Agent 自己报告的会话模式守住「先问宿主」：框架认识的 Agent 这个模式是已知的；框架不认识的 ACP 命令，要在 `RuntimeConfig.ask_mode` 里声明它会先询问宿主的那个会话模式，不声明就在 `safe` 下被拒绝（也可以明确改用 `permission_mode="allow_all"`）。

Agent 本身须先装好并登录：公开入口不安装它们，登录由各家 CLI 自己的登录命令完成。回合怎样取消、续接、挂载 MCP 与审批，见 [ACP_SYSTEM.md](src/myrm_agent_harness/toolkits/acp/ACP_SYSTEM.md)。这段示例由 CI 的干净环境冒烟（`scripts/fresh_install_smoke.py`）对着桩 Agent 原样运行，所以它与发布的 wheel 不会脱节。


## 🏗️ 架构概览

```
myrm-agent-harness/          # 本仓库根（示意）
├── src/
│   └── myrm_agent_harness/
│       ├── api/                     # 对外公开 API（推荐 import 路径）
│       ├── core/                    # 框架无关基础层（security, events, hooks, config）
│       ├── agent/                   # Agent 核心（BaseAgent, SkillAgent, 技能, 中间件, 元工具）
│       ├── runtime/                 # 单实例守护（checkpoint、context 生命周期、quota、doctor）
│       ├── infra/                   # 基础设施（消息投递持久化、链路追踪）
│       ├── observability/           # 全局监控与诊断（Prometheus, Diagnostic Protocol）
│       ├── backends/                # 后端抽象（skills, storage, profiles, secrets）
│       ├── toolkits/                # 通用工具包（不与 agent/ 耦合，可独立使用）
│       │   ├── code_execution/      # 沙箱代码执行（Agent-in-Sandbox）
│       │   ├── storage/             # 存储（Local 后端）
│       │   ├── memory/              # 可插拔记忆系统
│       │   ├── retriever/           # 检索原语（嵌入/BM25/融合/重排/分块）
│       │   ├── mcp/                 # MCP 协议集成
│       │   ├── browser/             # 浏览器自动化
│       │   ├── web_search/          # 网络搜索
│       │   ├── web_fetch/           # 网页抓取
│       │   ├── context_bundle/      # ContextBundle 统一上下文卷
│       │   ├── tasks/               # 异步作业队列（异步入图等）
│       │   ├── cron/                # 定时任务
│       │   ├── kanban/              # 多任务看板
│       │   └── llms/                # LLM 管理（模型传输层、工厂、适配器）
│       ├── eval/                    # Agent 行为评估框架
│       └── utils/                   # 通用工具函数
│
├── tests/                           # 测试套件（单元 / 集成 / 架构门禁 / 性能）
├── harness_packaging/               # 分发构建（Nuitka compiled-core + release wheel）
└── scripts/                         # 边界检测、构建与发布脚本
```

详细架构说明请参考 [ARCHITECTURE.md](ARCHITECTURE.md)。

### Toolkits 模块分区

`toolkits/` 按职责分为三区，安装时通过 `pyproject.toml` 的 optional extras 按需启用（`pip install "myrm-agent-harness[browser,retrieval,...]"`）。

| 分区 | 模块 | 说明 | Optional extra |
|------|------|------|----------------|
| **Core** | `code_execution`, `storage`, `mcp`, `context_bundle`, `llms`, `memory`, `network`, `retriever`, `web_search`, `web_fetch`, `vector`, `file_parsers` | Agent 运行时基础能力；PDF（pdfplumber）、HTML（bs4/lxml）等已在主依赖 | `[file-parsers]` Office；`[retrieval]` 代码分块+BM25；`[acp]` 外部 Agent；`[bedrock]` Bedrock 的 AWS 凭证链与签名；`[observability]` Prometheus+OTEL；`qdrant`, `web` 等 |
| **Integrations** | `browser`, `computer_use`, `acp`, `openapi_bridge`, `vision`, `tts` | 外部系统/协议集成，按需安装 | `browser`, `computer-use`, `image-processing`, `acp`, `observability` |
| **Product-adjacent** | `kanban`, `cron`, `automation`, `wiki`, `tasks`, `workspace`, `security` | 通用 Protocol 实现，零 `agent/` 依赖；Myrm 产品默认启用，第三方可按需选用 | 多数无 extra |

框架层模块（非 toolkits）：`api/`（公开入口）、`agent/`、`runtime/`、`core/`、`infra/`、`backends/`、`eval/`、`utils/`。

### 架构原则

1. **框架-业务分离**
   - ✅ 框架层：纯技术概念（`session_id`, `workspace_root`）
   - ✅ 业务层：用户特定逻辑（`user_id`, `chat_id`）
   - ✅ 层间零耦合

2. **协议驱动设计**
   - ✅ 仅 3 个核心协议：`SandboxExecutor`, `StorageProvider`, `SkillBackend`
   - ✅ 易于扩展和测试
   - ✅ 依赖注入友好

3. **性能与 I/O**
   - ✅ 可选缓存层与全异步 I/O
   - ✅ 路径解析集中封装，便于在各执行器复用
   - ℹ️ 具体吞吐与延迟以目标环境与基准测试为准

4. **类型安全与测试**
   - ✅ 静态类型与测试配置见 `pyproject.toml`
   - ✅ 包内避免无约束的 `Any`（按模块逐步收紧）
   - ✅ 回归依赖 `pytest` 与 CI/本地检查命令

5. **分形自文档系统**
   - ✅ 四层文档结构：ARCHITECTURE.md → xxx_SYSTEM.md / xxx_DESIGN.md → _ARCH.md → 文件头 I/O/P 注释
   - ✅ 语义链接网络：INPUT 引用 POS，形成自组织系统
   - ✅ 自愈机制：POS 变化时自动触发连锁更新
   - ✅ 树状+网状结构：纵向层次清晰，横向依赖明确
   - 详见 [ARCHITECTURE.md](ARCHITECTURE.md)

## 核心协议（仅 3 个！）

本库使用最小化的协议架构，以最少的样板代码实现最大的灵活性：

### 1. CodeExecutor（必需）

在执行环境中执行 Python 与 Bash（`execute` 与 `execute_bash` 均为抽象方法，需同时实现）：

```python
from myrm_agent_harness.toolkits.code_execution import CodeExecutor, ExecutionContext, ExecutionResult

class MyCodeExecutor(CodeExecutor):
    async def execute(self, context: ExecutionContext) -> ExecutionResult:
        ...

    async def execute_bash(self, context: ExecutionContext) -> ExecutionResult:
        ...
```

### 2. SkillBackend（必需）

加载技能和技能内容：

```python
from myrm_agent_harness.api import SkillBackend
from myrm_agent_harness.backends.skills.types import SkillMetadata

class MySkillBackend(SkillBackend):
    async def list_skills(self) -> list[SkillMetadata]:
        ...
    async def load_skills(self, skill_ids: list[str]) -> list[SkillMetadata]:
        ...
    async def get_skill_content(self, skill_name: str) -> str:
        ...
    async def get_skill_resources(self, skill_name: str, path: str) -> bytes:
        ...
    async def list_skill_resources(self, skill_name: str) -> list[str]:
        ...
```

### 3. StorageProvider（必需）

统一文件系统和存储操作：

```python
from myrm_agent_harness.toolkits.storage import StorageProvider

class MyStorageProvider(StorageProvider):
    async def read(self, path: str) -> bytes:
        ...
    async def write(self, path: str, content: bytes) -> None:
        ...
    async def list(self, path: str = "") -> list[str]:
        ...
    async def exists(self, path: str) -> bool:
        ...
    async def delete(self, path: str) -> None:
        ...
    # 便捷方法
    async def read_text(self, path: str, encoding: str = "utf-8") -> str:
        ...
    async def write_text(self, path: str, content: str, encoding: str = "utf-8") -> None:
        ...
    async def resolve_path(self, workspace: str, relative_path: str) -> str:
        ...
```

### 可选特性

#### Artifact 收集

启用 artifact 收集以追踪生成的文件：

```python
async def on_artifacts_ready(event: dict[str, object]) -> dict[str, object] | None:
    # 框架层提供文件路径和读取函数
    # 业务层处理持久化（user_id, chat_id, URLs）
    artifacts_data = event["data"]  # [{filename, path, type}, ...]
    read_content = event["read_content"]  # async function(path) -> bytes
    ...
    return event  # 返回的事件会继续推送到 agent.run() 的事件流；返回 None 则丢弃


# 创建 Agent 时启用 artifact 收集（需同时提供 on_artifacts_ready，否则不发出 artifacts_ready 事件）
agent = await create_skill_agent(
    spec,
    llm_config=LLMConfig(model="gpt-4", api_key="sk-..."),
    collect_artifacts=True,  # 默认：False
    on_artifacts_ready=on_artifacts_ready,
)
```

**架构设计**：
- 框架层：仅追踪文件路径（无 user_id/chat_id）
- 业务层：处理持久化、URL 生成、用户关联

#### 内置工具配置

框架内置的元工具由 `create_skill_agent` 的布尔参数开关；网络搜索、网页抓取等领域工具由业务层创建后经 `tools=` 传入（见上文「使用业务工具」）：

```python
agent = await create_skill_agent(
    spec,
    llm_config=LLMConfig(model="gpt-4", api_key="sk-..."),
    enable_shell_tools=True,  # 默认：True
    enable_planning=False,  # 默认：False
)
```

## 🚀 1.0.0 新特性

### 统一路径解析 🗺️
```python
from myrm_agent_harness.toolkits.code_execution.utils import WorkspacePathResolver

# 本地路径 → 容器路径
container_path = WorkspacePathResolver.to_container_path(
    "/Users/me/project/script.py",
    "/Users/me/project"
)
# → "/workspace/script.py"

# 容器路径 → 本地路径
local_path = WorkspacePathResolver.to_local_path(
    "/workspace/script.py",
    "/Users/me/project"
)
# → Path("/Users/me/project/script.py")
```

**能力**：
- 统一本地路径与容器工作区路径的解析规则
- 覆盖 `.`、`..`、符号链接与 Unicode 等常见边界情况
- 配套单元测试见 `tests/` 中沙箱与路径相关用例

---

### 多执行模式支持 🐳☁️
```python
from myrm_agent_harness.toolkits.code_execution import (
    ExecutionConfig,
    ExecutionContext,
    ExecutionMode,
    create_executor,
)

executor = create_executor(ExecutionConfig(mode=ExecutionMode.LOCAL))
executor.bind_workspace("/path/to/workspace")
result = await executor.execute(ExecutionContext(code="print('hello')"))
```

**沙箱承载**：`myrm-control-plane` 支持 Docker / Docker+gVisor / Fly.io 后端；harness 的 `ExecutionMode` 只有 `LOCAL`，Agent 在所选云电脑内以 `LocalExecutor` 执行代码。

---

## 📚 文档导航

> 💡 **文档系统说明**：本项目采用**分形自文档系统**，通过四层文档结构（ARCHITECTURE.md → xxx_SYSTEM.md → _ARCH.md → 文件头 I/O/P）和语义链接网络（INPUT 引用 POS）形成自组织文档体系。详见 [ARCHITECTURE.md](ARCHITECTURE.md)。

### 快速开始
- [快速开始](#快速开始) - 2 分钟上手

### 架构与设计
- [架构总览](ARCHITECTURE.md) - **必读**：分形自文档系统、系统设计、模块导航、AI 工作流程

### 技术方案文档
- [记忆系统](src/myrm_agent_harness/toolkits/memory/MEMORY_SYSTEM.md) - 可插拔记忆系统设计
- [浏览器系统](src/myrm_agent_harness/toolkits/browser/BROWSER_SYSTEM.md) - 浏览器自动化系统设计

### 核心子系统

### 测试

---

## 🎯 设计原则

1. **框架-业务分离**：框架层只知道 `session_id`，不知道 `user_id`、`chat_id`
2. **协议驱动设计**：仅 3 个核心协议，易于扩展
3. **性能优先**：智能缓存、异步 I/O、高效算法
4. **类型安全**：以严格类型与静态检查约束包内代码
5. **测试**：用 `pytest` 持续验证；新增行为应带对应用例
6. **可维护性**：模块边界清晰，文档与代码同步更新
7. **分形自文档**：自组织、自愈的文档系统，代码与文档同步演化

---

## 📊 项目状态

- **功能范围**：以本仓库 `src/myrm_agent_harness/` 与 `tests/` 为准；各子系统在对应 `*_SYSTEM.md` / `*_DESIGN.md` 中说明职责与依赖。
- **验证**：在包根目录执行 `pytest tests/`；覆盖率与门禁见 `pyproject.toml` 中 `[tool.coverage.*]`。
- **性能**：若需对外宣称加速比或延迟上限，请附可复现实验命令与环境（例如性能测试标记与数据集），本文档不列举固定数字。

---

## 🤝 贡献指南

本仓库为 **MIT 开源** 项目，欢迎社区贡献。请参考 [ARCHITECTURE.md](ARCHITECTURE.md) 了解分形自文档系统和架构约束。

### 贡献者快速开始

```bash
# 克隆和设置
git clone <repo-url>
cd myrm-agent-harness
uv sync --python 3.13 --locked --extra all --group dev
source .venv/bin/activate

# 与 CI 相同：严格按 uv.lock 安装。修改 pyproject.toml（依赖、extras、version）后运行
# `UV_DEFAULT_INDEX=https://pypi.org/simple uv lock` 并提交 uv.lock，否则 `--locked` 会失败。
# 不要在镜像源下直接 `uv lock`：它会把所有包的 registry 与下载 URL 改写成镜像地址，
# `tests/architecture/test_core_dependencies.py` 会拦截这种 lock。
# compiled-core* 平台包发版前不在 PyPI 上，开发锁通过 [tool.uv] exclude-dependencies（需 uv ≥ 0.9.8）排除它们。

# ⚠️ 重要：安装 pre-commit（自动化边界检测）
pip install pre-commit
pre-commit install

# 运行测试（默认串行 + 安全 marker 过滤，避免本机内存打满）
pytest -v

# 全量（含 integration / e2e / performance）
pytest -m "" -v

# 浏览器 / 性能用例单独跑
pytest -m "integration or e2e" -v --timeout=600
pytest -m performance -v

# 运行架构检测
pytest tests/architecture/ -m architecture -n0 -v

# 检查代码质量
ruff check .
mypy src/myrm_agent_harness
```

### 架构边界保护

自动化边界检测系统，确保框架层不依赖业务层：
- 🛡️ **白名单模式**：默认拒绝策略，新模块自动拦截
- 🔍 **全面检测**：静态导入 + 动态导入 + exec/eval + f-string
- ⚡ **增量扫描**：pre-commit 只检查变更文件
- 🔧 **自动修复**：`python scripts/boundary_check.py --fix` 一键注释违规代码
- 🚫 **CI 门禁**：PR 必须通过边界检测
- 📊 **智能报告**：优先级分级（HIGH/MEDIUM/LOW）+ 统计信息
- 📈 **性能保护**：CI 自动检测性能回归（30%容忍度）

详见 [scripts/_ARCH.md](scripts/_ARCH.md) 了解完整使用方法。

### 文档更新规范

当修改代码时，必须遵循分形自文档系统的更新流程：
1. 修改代码文件
2. 更新文件头的 I/O/P 注释（如果依赖或输出变化）
3. 更新相关的 `*_SYSTEM.md` / `*_DESIGN.md`（如果设计/职责变化）
5. 更新技术方案文档 `xxx_SYSTEM.md`（如果技术方案变化）
6. 更新 `ARCHITECTURE.md`（如果顶层架构变化）

详见 [ARCHITECTURE.md - AI 工作流程](ARCHITECTURE.md#-ai-工作流程)

---

## 📄 许可证

当前为 **MIT 开源**许可（详见 [LICENSE](LICENSE) 与 `pyproject.toml`）。可自由使用、修改与分发，需保留版权与许可声明。

---

## 🙏 致谢

- 基于 [LangChain](https://github.com/langchain-ai/langchain) 构建
- 性能优化源于生产环境实践

---

## 🎯 目标

让代码、文档和架构形成一个**自指、自愈、自组织的分形系统**。

---

**⭐ 如果这个项目对你有帮助，请在 GitHub 上给它一个 Star！**

