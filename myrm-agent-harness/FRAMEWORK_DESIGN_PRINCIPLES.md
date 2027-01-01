# Myrm Agent Harness 框架设计原则

> **定位**：`myrm-agent/myrm-agent-harness/` 是业务无关的底层执行引擎与编排框架，随 `myrm-agent`（MIT）仓库分发。
> **许可**：MIT，见 `LICENSE`。PyPI 包名 `myrm-agent-harness`。

任何对本目录的改动都必须满足下列约束。与代码不一致的条款以 **§8 已知偏离** 为准：缺口在补齐前不得当作已生效的规则引用。

## 1. 框架与业务分离

- **零业务规则**：不含用户体系、计费、渠道校验、多租户调度。
- **零反向依赖**：`src/myrm_agent_harness/**` 只允许 import 自身与第三方包。业务层与宿主包前缀（以 `scripts/boundary_config.py` 的 `BANNED_PREFIXES` 为准）被硬拦截，由 pre-commit `harness-boundary-check` 与 CI `harness-boundary.yml` 全量执行。
- **核心依赖 27 项**：`[project].dependencies` 只有 27 个运行时包，由 `tests/architecture/test_core_dependencies.py::test_core_dependency_count_is_stable` 锁定。浏览器、Qdrant、检索、OCR、FastAPI 宿主适配全部是 optional extras；harness 源码不 import `fastapi`。
- **契约优先**：跨层扩展点用 `Protocol` 或 Pydantic 模型定义（`api/protocols.py`、`api/hooks.py`、`toolkits/**/protocols.py`）。业务系统实现契约，框架不反向读取业务文件。
- **单实例、单用户**：一个 agent 实例服务一个用户；多用户靠多进程 / 多容器 / 多实例横向扩展。框架内不得引入租户隔离、跨用户共享状态或隐式 `user_id`。

## 2. 类型与代码质量

目标是 `mypy --strict` 全绿、`ruff check` 零告警；配置已就位（`pyproject.toml` 的 `[tool.mypy] strict = true` 与 `[tool.ruff.lint]`）。

当前实测（3232 个源文件）：

| 项 | 实测 |
|---|---|
| `mypy` | 2252 errors / 430 files |
| `ruff check src/` | 1331 errors |
| `Any` 注解 | 71 文件 / 198 处 |
| 缺返回类型注解 | 68 处（`no-untyped-def`） |

因此：

- 新增代码必须全量 Type Hints，不得引入新的 `Any`；确有必要时在同一行注释说明理由。
- 存量问题按「改到哪清到哪」处理；不得以「已开 strict」为据判断现有代码已合规。
- 类型与 lint **不在门禁内**：`.pre-commit-config.yaml` 的 7 个 hook 与所有 workflow 都不跑 mypy / ruff / pyright，违规不会被自动拦截。

## 3. 架构四不

1. **不为向后兼容留包袱**：不加 shim、不为改名保留旧名、不维护双份实现。
2. **不绕过持久化契约**：Memory / Artifacts / Checkpoints 走 `toolkits/storage` 的 `StorageProvider`、`ArtifactVault` 或 `runtime/checkpointing`；跨会话业务状态不得只存内存。
3. **不把大数据塞进 Prompt**：超阈值结果落 `ArtifactVault`，用 `vault://<uuid>` 指针传递（`agent/artifacts/vault.py` 的 `VAULT_PREFIX`）；禁止把千行文本拼进消息。
4. **不写偷懒实现**：核心调度必须具备并发与崩溃语义。SQLite 走 WAL 加固（`utils/db/sqlite/hardening.py`），文件写走 `infra.atomic_write`，子 agent 扇出受深度上限与并发闸门约束（`agent/sub_agents/manager.py` 的 `_MAX_GLOBAL_SPAWN_DEPTH = 3` 与 `asyncio.Semaphore`）。

## 4. 同沙箱零拷贝

`Agent-in-Sandbox`：主 agent、子 agent、bash、浏览器、文件系统同处一个隔离卷。大结果只在卷内落盘一次，agent 之间传 `vault://<uuid>`：

- Vault 位置：`{workspace_root}/.agent/vault`（`core/artifacts/paths.py` 的 `WORKSPACE_AGENT_DIR_NAME` / `ARTIFACT_VAULT_DIR_NAME`），可用 `AGENT_WORKSPACE_VAULT_RELATIVE` 重定位。
- 写入返回 `vault://<uuid>`（`agent/artifacts/vault.py` 的 `put_*`）；读取走 `file_read_tool` 或 `ArtifactVault.get`。
- 已接入该路径的两处：子 agent 超长输出（`agent/sub_agents/executor_helpers.py` 超限即 `put` 进 Vault 并返回指针）、MCP 超大响应（`toolkits/mcp/result_processing.py` 的 `OversizedResultHandler`，由业务层注入；未注入或失败时退化为头部截断）。matplotlib 图走的是另一套 `MyrmImage` 控制序列（`toolkits/code_execution/executors/common/wrapper_script.py`），不是 Vault 对象。

## 5. 分发与发布

**唯一发布流程**：仓库根的 `.github/workflows/harness-publish.yml`（GitHub 只执行仓库根的工作流目录）。`harness-v<version>` tag → `scripts/verify_release_tag.py` 校验 tag 与 `pyproject.toml` 版本一致 → 矩阵编译 8 个平台 core wheel（`scripts/build_core.py`）→ 剥离源码的 release wheel（`scripts/build_release_wheel.py`）→ `scripts/validate_pypi_wheels.py` 校验全套产物 → 按项目逐个以 OIDC 上传 release wheel 与各平台 core wheel → `scripts/verify_pypi_publish.py` 校验索引。

- `harness_packaging/core_manifest.yaml` 是编译范围的 SSOT（10 个目录 → 120 个叶子模块），`scripts/sync_distribution_metadata.py` 据此生成 `runtime/install_guard/_generated/core_ip_manifest.py` 与 `compiled-core` pin。
- 平台矩阵：`harness_packaging/platforms.py` 的 8 个 key（含 2 个 musl），与仓库根 `.github/core-platform-matrix.json` 一致；每个 key 在与其 CPU 相同的原生 runner 上构建（Nuitka 不能交叉编译），wheel 校验读取编译产物头里的 CPU，与 key 不符即失败。
- `verify-harness-distribution` 校验「包能导入 + 公开 API 可解析」；发行模式下额外由 `runtime.install_guard.probe` 校验 release/core 版本与平台 key 一致。
- 本地等价流程：`uv sync --group build && .venv/bin/python scripts/assemble_production.py`（`--install` 可直接装进消费方 venv）。

**公开面**：外部消费者只允许 `from myrm_agent_harness.api import ...`（`api/__init__.py` 的 `_EXPORTS` 惰性导出 + `api/__init__.pyi` 类型镜像，由 `tests/api/test_public_surface.py` 校验一致性）。其余子模块是内部实现，不构成兼容承诺。

## 6. 基础设施环境变量 vs Agent 配置

| 类别 | 配置方式 | 示例 |
|---|---|---|
| Agent 行为 | API / YAML / Pydantic | `AgentConfig`、`LLMConfig`、技能开关 |
| 基础设施路径 | 可选环境变量，由部署层注入 | `MYRM_DATA_DIR`、`MYRM_PERSISTENT_ROOT`、`MYRM_LOCALES_DIR`、`MYRM_GATEWAY_*` |

框架不隐式读取 Agent 行为环境变量；`LLMConfig.from_env()` 仅在调用方显式调用时生效。

路径规则：Myrm 自有的持久化路径都从同一个状态根派生，状态根只有一个解析入口 `infra/data_dir.py::resolve_data_dir()`（`MYRM_DATA_DIR`，未设置时 `~/.myrm`；server 经 `myrm_agent_harness.api` 导出的同名函数使用）。云沙箱里按沙箱区分的状态用同文件的 `resolve_workspace_state_dir()`：显式设置了 `MYRM_DATA_DIR` 就用它，否则存在 `/workspace/` 时落 `/workspace/.myrm`，再否则 `~/.myrm`。

禁止用 `Path.home()` 或 `"~/…"` 手拼 Myrm 目录：隔离进程（测试、E2E、第二个 profile）靠重定向 `MYRM_DATA_DIR` 互不触碰，手拼的路径会绕过它，读写别人的数据。两道门禁守住：harness `tests/infra/test_state_paths_isolated.py`（运行代码：把 `HOME` 指到别处、给进程独立状态根，每条默认状态路径都必须落在状态根内）与 server `tests/architecture/test_state_paths_follow_data_dir.py`（扫描 server 与 harness 源码，登记表里每一项都写明为何安全）。

| 变量 | 已设置 | 未设置 |
|---|---|---|
| `MYRM_DATA_DIR` | 状态根 `{root}`：`{root}/storage`（`toolkits/storage/config.py`）、`{root}/.estop_state.json`（`agent/security/guards/estop.py`）、`{root}/subagent_checkpoints.sqlite`（`agent/sub_agents/checkpointer.py`）、`{root}/file_snapshots`、`{root}/venvs` 等，用法见各模块 `[INPUT]` 里的 `infra.data_dir` 条目 | `~/.myrm` |

不经过该入口、也不手拼主目录下 Myrm 目录的路径分两类：

| 类别 | 路径 | 位置 |
|---|---|---|
| 有意的例外 | ACP 工具链安装 `~/.myrm-agent/toolchains`：按版本号分目录、所有 Myrm 进程共用的第三方安装，如同包管理器缓存；宿主用 `MYRM_TOOLCHAIN_DIR` 指向自己的目录，每次调用时读取，安装、探测与启动环境始终一致 | `toolkits/acp/toolchains/manager.py::toolchain_base_dir` |
| 有意的例外 | 记忆导入读取其他工具（`~/.claude`、`~/.codex` 等）自己的历史目录，不属于 Myrm 目录 | `toolkits/memory/onboarding/adapters.py` |
| 已知偏离（§8） | 未设置 `MYRM_DATA_DIR` 时落 cwd 相对的 `.myrm/…`：子 agent JSON checkpoint（已设置 `{root}/checkpoints`）、Camoufox 指纹（已设置 `{root}/browser_fingerprints`）、动态工作流事件库的回退（优先落工作区 `.myrm/`，取不到工作区才看 `MYRM_DATA_DIR`，再回退 cwd） | `agent/sub_agents/checkpoint/saver.py`、`toolkits/browser/pool/pool_scheduling.py::_resolve_fingerprint_dir`、`agent/dynamic_workflow/paths.py` |
| `MYRM_PERSISTENT_ROOT` | `.context` / `.memories` / `workspace` 由它派生 | `/persistent` |
| `MYRM_TOOLCHAIN_DIR` | ACP 工具链安装目录（外部 CLI 与其专用 Node） | `~/.myrm-agent/toolchains` |
| `MYRM_LOCALES_DIR` | 覆盖诊断 i18n 目录 | 内置 `agent/errors/diagnostics/i18n/locales/`（en / zh-CN） |
| `MYRM_GATEWAY_URL` / `_TOKEN` | 第三方工具中继地址与凭证 | 不需要该能力时不必设置 |

`MYRM_PERSISTENT_ROOT` 必须每次调用时读取（`core/paths.py::get_persistent_root`，由 `runtime/paths/execution_paths.py` 转发），禁止在导入时快照成常量；部署层在启动之后设置也必须对所有调用方生效。路径根原语放 `core/` 而非 `runtime/`，因为 `toolkits/` 需要根路径但禁止 import `runtime/`；消费方同样按调用时求值，不得缓存——bash 路径白名单直接取 `core/paths.py::get_context_root()`（`toolkits/code_execution/security/validator.py`），因此改根之后 `.context` 仍在该白名单内。

**框架边界**：不得硬编码 monorepo 路径，不得反向读取 `myrm-agent-server` 的文件。i18n、checkpoint、storage 必须自带默认数据或提供注入点（`register_translations()`、`StorageProvider`、checkpointer 工厂）。

## 7. 外部工具暴露：当前的两个结局

MCP 服务器与 OpenAPI 服务的工具溢出走同一条规则：预算与降级由 `agent/_factory/direct_budget.py` 定、`agent/_factory/external_tools.py` 执行（`mcp_routing.py` / `openapi_routing.py` 只负责连接与加载）。所有服务共用一个 Turn1 schema 池，放不下的按 schema 从大到小整服降级为脚本 skill，与服务的种类、与提供方把工具拆成几个服务无关；不提供工具级延迟与盲调网关，理由见 `TOOL_DESIGN_STRATEGY.md` §10.2：

| 结局 | 条件 | 模型侧表现 |
|---|---|---|
| **Direct FC** | 服务留在共享池内：所有 MCP 服务器与 OpenAPI 服务的 schema 合计 ≤ `AGGREGATE_DIRECT_TOKEN_BUDGET`（**15,000 tok**）；超出时最大的整服先被降级，直到剩下的装得下 | Turn1 给完整 JSON Schema，原生 `tool_call` |
| **PTC（脚本）** | 被降级的服务（MCP 与 OpenAPI 同规则）；已知上下文窗口 ≤ `SMALL_CONTEXT_WINDOW_TOKENS`（**32,768 tok**）且脚本可运行时池为 0，所有服务都走脚本 | `skill_select_tool` → 在 `bash_code_execute_tool` 里写 Python；细节文档 `/mcp/{skill}/<func>.md` 用 `file_read_tool` 按需读 |

- 走 PTC 的 skill（MCP 与 OpenAPI 都是）只能从脚本里调用：Agent 自己的配置没有可运行脚本的工具（shell 工具关闭或 `no_builtin_tools`）时，装配以 `ConfigIncompleteError`（`external_tools_require_shell`）失败，而不是交付一个目录里列着永远调不通的函数的 Agent；被委派的子 Agent 若所持能力句柄不含 EXECUTE，它自己的任何设置都改变不了这一点、其余工具仍可用，则这些 skill 被跳过并记 warning，子 Agent 照常构建（`agent/_factory/external_tools.py`）。
- Direct FC 的 schema 预处理：描述截断到 2048 字符、`$ref` 内联、key 规范化排序（保 prompt cache 前缀稳定）、非规范 key 重命名、深层 schema 扁平化为点号路径、调用时反向还原；工具名统一加 `mcp__{server}__{tool}` 前缀。
- PTC 的三级渐进披露：L1 元数据 → L2 SKILL.md（带工具签名，超预算退化为仅列名；仅列名也放不下时截掉尾部，截断提示指向 `/mcp/{skill}:K-`，`file_read_tool` 读它按条目号翻页列出其余函数名）→ L3 单工具文档（`agent/skills/mcp/core_generator.py`）。
- **不采用的形态**：`catalog_invoke` / `capability_invoke_tool` /「一个 invoke 工具代理所有 deferred MCP」/ RUNTIME 池 + Turn1 proxy gateway（盲调，准确性劣于 PTC）。
- 窗口取 `AgentRuntimeSpec.max_context_tokens`，未设置时取主模型的窗口（`get_model_context_limit`；`PrivacyRoutingModel` 取云端与本地中较小者，`ManagedLLM` 只看主模型、不看兜底模型，`KeyPoolLLM` 看主实例）。窗口未知按标准池 15,000 tok；脚本不可运行时即使窗口很小也保持标准池，因为被降级的服务将完全无法调用。
- 窗口有两个读取点、生命期不同：工具池分档读装配期的 `AgentRuntimeSpec.max_context_tokens`，装配后模型可见 `tools[]` 固定（唯一由框架在续接线程内增加工具数组的路径是技能目录首次越过内联预算时挂载 `skill_search_tool`，重编译 graph 且此后只增不卸；MCP `tools/list_changed` 只刷新执行层，不改模型可见工具表）；压缩与摘要阈值读每次请求的 `AgentContext.max_context_tokens`（缺省按 128,000 算），不读前者。框架不把两处并成一个读取点（并到装配期，请求带来的窗口不再生效；并到请求级，工具池随请求抖动、破坏前缀缓存），也不在装配期告警（装配期看不到请求级的值），嵌入者自己给两处同一个值。
- 阈值目前只有两个：合计 15,000 与小窗口 32,768。33K 到 64K 之间的窗口仍按标准池，该区间的抖动不由本规则处理。
- 目前的工具暴露模型与动作空间就是上述两个结局；连接稳定性、OAuth、stdio 生命周期、重试属于实现细节，可独立演进。

**门禁现状**：`tests/architecture/test_mcp_routing_two_outcomes.py` 与 `test_openapi_fail_loud_gate.py` 跑在 `harness-boundary.yml` 的 `-m "architecture and not slow"` 里。`tests/conftest.py::pytest_collection_modifyitems` 按目录给 `tests/architecture` 下的所有测试打 `architecture` marker，不依赖各文件自己写 marker；`tests/architecture/test_architecture_marker.py` 断言这一点。

## 8. 已知偏离（规则已定，代码未达）

以下缺口是当前真实状态，引用对应条款前先确认是否已修复。

| 条款 | 偏离 | 证据 |
|---|---|---|
| §3 第1条 不留兼容包袱 | 5 个源文件保留 `Backward-compatible alias` / `Legacy alias` | `core/security/missing_semantics.py`、`toolkits/browser/pool/extension_bridge.py` 等 |
| §3 第2条 走持久化抽象 | 子 agent checkpoint 直接落文件系统，不经 `StorageProvider` | `agent/sub_agents/checkpoint/saver.py` 只用 `MYRM_DATA_DIR/checkpoints` + `atomic_write` |
| §6 路径规则（单一状态根入口） | 一批状态目录仍用 cwd 相对的 `.myrm/…` 默认路径：不碰主目录，但依赖工作目录。harness：子 agent checkpoint、Camoufox 指纹、动态工作流事件库回退、技能进化库（`.myrm/skills_evolution.db`）、嵌入缓存（`.myrm/embeddings.db`）、技能状态（`.myrm/skills`）；server：功能配置、任务气囊、评测数据集与报告、认证审计日志。改成状态根之前要先迁移已有 cwd 相对目录里的数据 | `agent/sub_agents/checkpoint/saver.py::_default_checkpoint_storage_path`、`toolkits/browser/pool/pool_scheduling.py::_resolve_fingerprint_dir`、`agent/dynamic_workflow/paths.py`、`agent/skills/evolution/infra/integration.py`、`backends/skills/state_manager.py`；server `app/services/features/feature_config_service.py`、`app/services/checkpoint/task_airbag_service.py`、`app/core/eval/`、`app/middleware/auth_audit.py` |
| §5 发行状态 | `[compiled-core]` / `[compiled-core-musl]` 指向的 rc6 平台包未发布，两个 musl 项目在 PyPI 不存在，装 `[compiled-core]` 会解析失败 | PyPI 最新 0.1.0rc5；`pyproject.toml` 已 0.1.0rc6 |
| §2 类型目标 | 无 lint / 类型门禁；mypy 2252、ruff 1331 未清 | 见 §2 实测表 |

维护要求：修改框架行为、阈值、发布路径或门禁时同步更新本文对应条款。新增偏离要么修掉，要么在本表登记，不允许只在代码里悄悄存在。
