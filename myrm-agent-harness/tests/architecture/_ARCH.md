# tests/architecture/ 模块架构

## 架构概述

CI 架构门禁：层边界、分形文档、PyPI wheel 打包不变量、tool registry 一致性。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
| --- | --- | --- | --- |
| `test_toolkits_agent_boundary.py` | Gate | AST：`toolkits/` 禁止 import `myrm_agent_harness.agent` | — |
| `test_no_out_of_repo_imports.py` | Gate | AST：module-level 的每条绝对 import 必须能在仓库内（含本包）、标准库、`uv.lock` 声明的依赖或同目录模块里解析（裸名只认同目录的模块，仓库里别处的同名文件不算）；既拦「向上爬出检出再注入 `sys.path`」，也拦「不改路径、直接 import 仓库外的模块」；含检测器自证 sample，防退化为 no-op | — |
| `test_sub_agents_types_boundary.py` | Gate | `sub_agents/types.py` 禁止依赖 `agent.meta_tools.*`，并锁定 `hitl_tool_policy` canonical SSOT 导入 | — |
| `test_utc_normalisation_single_source.py` | Gate | AST：`x.tzinfo` 在 `if` / 三元判断里被读后，同一作用域内又以 `x.replace(tzinfo=UTC)` 手写补 UTC 一律报错，须改走 `as_utc`；扫描 `src/` 与 `tests/`，唯一豁免 `utils/time_utils.py`；自带正反例与扫描范围自检 | — |
| `test_toolkits_test_mirror.py` | Gate | `tests/toolkits/<name>/` 须镜像 `src/.../toolkits/<name>/` 且含 `test_*.py` | — |
| `test_backends_agent_boundary.py` | Gate | AST：`backends/` 禁止 module-level import `myrm_agent_harness.agent` | — |
| `test_no_src_test_support.py` | Gate | `src/myrm_agent_harness/test_support/` 目录不得存在 | — |
| `test_toolkits_vendor_boundary.py` | Gate | `toolkits/` 禁止 top-level vendor 包名 / vendor 前缀模块名 | — |
| `test_artifact_vault_path_boundary.py` | Gate | harness `src/` 禁止 `.myrm/vault` 等品牌 vault 路径字面量 | — |
| `test_harness_boundary.py` | Gate | harness 禁止 import 业务层（server/control-plane） | — |
| `test_tls_single_trust_source.py` | Gate | AST：除 `infra/tls_compat.py` 外，harness `src/` 不得直接构造 TLS 上下文（`SSLContext(...)`、`_create_unverified_context(...)`），否则绕过企业网络兼容开关与系统证书库；按名字匹配直接调用（含模块别名与 `from ... import` 后的调用，不含改名导入、变量绑定、`getattr`）；自带扫描器正反例，并检查豁免模块仍在构造上下文 | — |
| `test_custom_event_single_source.py` | Gate | AST：除 `utils/event_utils.py` 外，harness `src/` 不得从 LangChain 导入 `dispatch_custom_event` / `adispatch_custom_event`——它们的事件只到 `astream_events` 回调，到不了流式执行器消费的 `custom` 流，事件无声丢失，发射方的测试只看得到自己的发射器被调用；按名字匹配 `from langchain... import`（含函数内导入，不含以模块属性访问的引用）；自带扫描器正反例，并检查包装模块仍保留 LangChain 回退 | — |
| `test_wheel_browser_assets.py` | Gate | wheel 须含 `browser/assets/ad_domains.txt`（≥3500 域） | — |
| `test_package_root_flat_layout.py` | Gate | 包根禁止平铺实现模块；`tests/` 根禁止散落测试模块；`runtime/install_guard/` 子包 layout 与 legacy 文件名回归 |
| `test_distribution_packaging.py` | Gate | 分发打包管线不变量（wheel build/install；`slow` 标记项在 CI `distribution-packaging-slow` job） | — |
| `test_distribution_wheel_artifact.py` | Gate | release/core wheel zip + `finalize_stripped_release_wheel` strip+verify；core wheel 里每个编译产物的 CPU 须等于平台键的 CPU（头里是别的 CPU、不是可识别的二进制、缺平台键戳、键不在发布平台集里，均失败） | — |
| `test_native_arch.py` | Gate | 从编译产物头读 CPU：Mach-O 薄 / 通用、ELF、PE 的合成头逐格式覆盖；截断、未知格式、不属于 x64 / arm64 的 CPU 返回空集；发布的每个平台都有解析路径 | — |
| `test_core_platform_matrix.py` | Gate | `.github/core-platform-matrix.json` 与 `PUBLISH_PLATFORMS` 一一对应；每个平台的 runner CPU 等于平台键的 CPU（Nuitka 不能交叉编译）；跑这道闸门的 `harness-boundary.yml` 的路径过滤含这份矩阵文件（它在 harness 目录之外，没有这条过滤，只改它的 PR 不会触发闸门） | — |
| `test_core_build_host_cpu.py` | Gate | `scripts/build_core.py` 在编译前拒绝 CPU 与构建机不符的平台键（不需要 Nuitka） | — |
| `distribution_wheel_helpers.py` | 辅助 | architecture 测试用最小合法 wheel zip 构造（core wheel 按平台键写入对应 CPU 的 Mach-O / ELF / PE 头） | — |
| `test_distribution_manifest_gate.py` | Gate | 算法区新增模块须 manifest 或 `@distribution-public` | — |
| `test_distribution_codegen.py` | Gate | manifest codegen 新鲜度 + core IP import 可加载 | — |
| `test_distribution_module.py` | Gate | install_guard probe/platform/verify 单元测试 | — |
| `test_no_legacy_distribution_imports.py` | Gate | 禁止 Python 源码 reintroduce `myrm_agent_harness.distribution` import | — |
| `test_unbounded_communicate_sites.py` | Gate | AST：`src/` 内每个 `.communicate(` 调用必须登记（文件 → 调用数 + 理由）：要么写明输出与时长已由命令本身限定，要么列入「待决」一栏（已知缺口，等待改用 `communicate_bounded` 或证明其边界）；未登记、调用数对不上（含文件已不再调用）都失败；只数 `.communicate(` 这一种写法；自带检测器正反例 | — |
| `test_outbound_model_calls.py` | Gate | AST：`src/` 内直接调用 `get_transport()` 或一次性补全 helper `acomplete_text` 的文件必须登记并写明其文本不含用户对话的理由；`toolkits/llms/`（出站隐私闸所在的 TransportChatModel）除外；自带检测器正反例与过期登记检查 | — |
| `test_event_queries_name_written_types.py` | Gate | AST：`src/` 内 `event_types=` 的每个字符串必须是 `EventLogger` 实际写入的事件类型（持久化类型 + `session_start`/`session_end`/`security_audit`）；查询一个无人写入的类型只会得到空列表，其后的代码永不执行；自带检测器正反例 | — |
| `test_public_api.py` | Gate | 公开 API 边界 smoke | — |
| `test_arch_no_placeholder.py` | Gate | `_ARCH.md` 禁止「见源码」等占位语 | — |
| `test_no_star_imports.py` | Gate | 禁止 star import | — |
| `test_lazy_exports_typed.py` | Gate | 带模块级 `__getattr__` 的包：`__all__` 必须是字面量，每个导出名都要有静态绑定（`if TYPE_CHECKING:` 镜像），镜像与惰性表（`_EXPORTS` / `_LAZY_IMPORTS`）一一对应，且每个导出名运行时可解析（否则类型检查器把它当 `object`，或首次使用才 AttributeError）；`api/` 由 `__init__.pyi` 镜像、由 `tests/api/test_public_surface.py` 校验；自带检测器正反例 | — |
| `test_no_delta_channel.py` | Gate | AST：harness `src/` 不得使用 `DeltaChannel`（检查点历史剪枝会让其丢失状态；含检测器正反例自证） | — |
| `test_python_parse_errors.py` | Gate | AST：`ast.parse` / `compile` / `ast.literal_eval` 外的处理器一旦写了 `SyntaxError`，就必须同时覆盖 `utils.python_parse` 里解析器对退化文本的其余失败（`PYTHON_PARSE_ERRORS`，`literal_eval` 为 `PYTHON_LITERAL_ERRORS`）；含检测器正反例自证 | — |
| `test_event_bus_naming_boundary.py` | Gate | 禁止 stale `EventBus` import（pubsub/broadcast rename 回归） | — |
| `test_manager_shared_barrel.py` | Gate | manager 共享 barrel 约束 | — |
| `test_tool_registry.py` | Gate | tool registry 与 `_TOOL_LAYERS` 一致 | — |
| `test_tool_registry_exemptions.py` | Gate | `LAYER_EXEMPT_TOOLS` 带到期日：未到期豁免才隐藏未挂载工具，过期后工具重新报缺；对应工具已删除或已登记的豁免按过期条目报错（合成 `ScanReport`，不扫源码） | — |
| `test_mcp_routing_two_outcomes.py` | Gate | 钉住当前外部路由的结果形态（`ExternalTools(direct_tools, skills, safety)`：direct/PTC 两种结局，外加为本 agent 工具评定的 `safety` 记录）、已删除的 catalog_invoke 产物与 MCP 面开关；`discover_mcp_servers` 只接受服务器列表、`route_external_tools` 只接受 spec、脚本开关与窗口，没有别的东西能让同一个 spec 在同一个模型上走不同的路；增加结局时随决策一起改本门禁 | — |
| `test_chat_model_wrappers_declare_models.py` | Gate | 持有聊天模型的聊天模型类（`PrivacyRoutingModel`、`ManagedLLM`、`KeyPoolLLM` 与将来的包装器）必须派生 `WrapsChatModels` 并声明背后的模型，否则窗口读不出，Agent 会被按默认窗口规划外部工具池（AST 扫描全部源码；先断言检测能看到已有的三个包装器，防止退化为空检查） | — |
| `test_mcp_prefix_single_source.py` | Gate | AST：工具名前缀 `mcp__{server}__` 只在 `toolkits/mcp/config.py`（`mcp_tool_prefix`）里推导，其余模块不得自己拼；`toolkits/acp/runtime/`（外部智能体自带的 `mcp__` 名字，不经服务器身份规则）除外；匹配字面 `mcp__` 开头的 f 字符串、`+`、`%` 与 `.format`（不含绑定到别处的常量或 `"__".join`）；检查两处豁免仍然有效（`mcp_tool_prefix` 还在、运行时目录仍在拼 `mcp__` 名字）；自带扫描器正反例 | — |
| `test_mcp_tool_name_single_source.py` | Gate | AST：完整的工具名 `mcp__{server}__{tool}` 只在 `toolkits/mcp/config.py`（`mcp_tool_name`）里拼装并截断到 64 个字符，其余模块不得自己调用 `sanitize_mcp_name_component` 或 `clamp_tool_name`（注册与裸名查找各拼一遍就会对不上）；检查 `mcp_tool_name` 仍在、仍然两步都做；自带扫描器正反例 | — |
| `test_acp_names_no_deployment_mode.py` | Gate | AST：`toolkits/acp/` 下任何模块都不得读取或命名部署形态（`DEPLOY_MODE` 环境变量、`deploy_mode`、`DeployMode`：变量、属性、参数、关键字、定义、导入与字符串，docstring 与注释除外）；是否允许某个 Agent 在某个部署上运行由宿主决定，库在本机、桌面与托管沙箱里行为一致；检查扫描范围含运行时与 `auth/`（不会空扫通过）；自带扫描器正反例（不含拼出来的键） | — |
| `test_mcp_annotations_gate.py` | Gate | AST：MCP 服务器自报的工具提示（`readOnlyHint` 等）只经 `toolkits/mcp/annotations.judge` 变成行为——并行安全位只有冲突闸门与回合台账两处读取者；除内置安全表与 `judge` 外没有任何调用点能抬高 `SafetyMetadata` 的 `is_concurrent_safe`，除内置表外没有调用点能抬高 `is_read_only` / `is_idempotent`；声明字段（`mcp_annotations`）只由转换器写、`recorded_annotations` 读；四个提示的名字（`readOnlyHint` 等及其 SDK 属性名）只出现在 `annotations.py`，其余模块不按名取用任何提示 | — |
| `test_openapi_fail_loud_gate.py` | Gate | 用不了的外部工具必须让装配失败而不是悄悄消失（AST 校验）：OpenAPI enabled 但 0 tools 须 fail-loud（`openapi_load_failed`，守卫在 `_factory/openapi_routing.py`）；有 skill 而 Agent 不能运行脚本须失败（`external_tools_require_shell`，守卫在 `_factory/external_tools.py`）；任何 factory 模块不得因体量拒绝服务（错误码集合里没有 `openapi_direct_budget_exceeded`）；builder 只经 `route_external_tools` 绑定外部工具 | — |
| `test_architecture_marker.py` | Gate | 本目录每个用例都带 `architecture` marker：`tests/conftest.py` 的收集钩子按目录补标（不靠文件自己写），`harness-boundary.yml` 的 `architecture and not slow` 因此不会静默跳过漏标的文件；钩子单测（目录内任意深度被标、目录外含同前缀的兄弟目录不被标）+ 会话内全量断言 | — |
| `test_skill_tool_boundary.py` | Gate | `skill_search_tool` ↔ `skill_market_tool` description 互指 + `<BoundSkills>` 运行时 XML 不回归（单元/集成覆盖） | — |
| `test_boundary_config.py` | Gate | boundary 配置完整性 | — |
| `test_boundary_autofix.py` | Gate | boundary `--fix` 行为 | — |
| `test_verify_release_tag.py` | Gate | release tag 与 `project.version` 对齐 | — |
| `test_verify_pypi_publish.py` | Gate | PyPI 发布后索引校验 | — |
| `test_validate_pypi_wheels.py` | Gate | wheel 产物数量/版本 + zip 内容 artifact 校验 | — |
| `test_check_fractal_docs.py` | Gate | 分形 `_ARCH.md` + strict IOP 头（`fractal_header_baseline.txt`）+ api/ 无 stub + `[INPUT]` 引用可解析 | — |
| `test_coverage_config.py` | Gate | `pyproject.toml` 的覆盖率 `exclude_lines` 只排除整行是 `...` 的桩体，不排除签名里带 `tuple[str, ...]` 的函数（匹配到 `def` 头会让整个函数退出统计） | — |
| `test_file_line_limit.py` | Gate | 单文件行数 baseline grandfather（新文件≤500；legacy 登记只许瘦） | — |
| `test_mixin_mro.py` | Gate | BrowserSession / TransportChatModel / SubagentExecutor / BashExecutor mixin MRO 顺序锁；TransportChatModel 的缓存标记恢复方法归 `TransportChatModelCacheMarkerMixin` | — |
| `test_executor_reexport.py` | Gate | `sub_agents/executor.py` `__all__` 聚合 re-export 完整性 | — |
| `test_bash_executor_reexport.py` | Gate | `meta_tools/bash/_executor/executor.py` `__all__` 聚合 re-export 完整性 | — |
| `test_bash_code_execute_tool_reexport.py` | Gate | `meta_tools/bash/bash_code_execute_tool.py` `__all__` 聚合 re-export 完整性 | — |
| `test_bash_native_ptc_removed.py` | Gate | bash 路径禁止 Turn1 native PTC stub（`_ptc_tools_ref` / `inject_ptc_for_python_execution` / `get_ptc_description`） | — |
| `test_cron_removed_symbols.py` | Gate | cron toolkit 已删符号零残留：`parse_loop_command_input` / `parse_natural_interval` / `is_top_of_hour_cron` / `compute_stagger_offset_s` / `active_streams`，以及先清空下次触发时间再运行的认领协议留下的符号（`claim_due` / `is_stale_run` / `list_orphaned_active` / `_recover_stale_runs` / `_active_jobs` / `_execute_and_persist` / `execute_fn`），按类别生成排障文案的 `generate_fix_suggestion`（投递失败只报类别与原因），以及目的地健康三态 `ConnectorHealthStatus`（由服务端按失败记录判定）、渠道集合 `_NON_OUTBOUND_CHANNELS`（哪些渠道不对外由应用决定）、连接器子进程失败类别 `PROCESS_ERROR`（没有投递会起子进程），都不得再出现在 `toolkits/cron` 的模块与 `_ARCH.md` 里（整词匹配，较长的名字不误报；含检测器正反例自证） | — |
| `test_no_ghost_registry_metadata.py` | Gate | `tool_registry.py` metadata maps 不得含无 @tool 源的幽灵键 | — |
| `test_types_reexport.py` | Gate | `backends/skills/types/` `__all__` 聚合 re-export 完整性 | — |
| `test_validate_arch_inventory.py` | Gate | `_ARCH.md` 文件表 vs 同级 `.py` 一致性（table-only 解析）；含 agent/ 与全 harness subprocess gate、单测与跨仓 server md-refs gate | — |
| `test_md_ref_validator.py` | Gate | `md_ref_validator.py` 单测：引用提取（显式路径·模块快捷引用·表格行首列目录）、渐退 symbol 剥离、解析顺序（相对路径·跨仓别名·包根·tests 镜像）、源码根发现、整树扫描的跳过规则（`prebuilt_skills/`·隐藏目录·白名单文档·本地台账 `*_BUGFIX_LOG.md`）、server 快捷引用 | — |
| `test_md_ref_inline_links.py` | Gate | md 反引号 span 与内联链接统一解析回归（链接提取·anchor 剥离、裸文件名链接、`{placeholder}` 符号行跳过、导入规格表首列源文件锚定、TS/JS 扩展名探测、拒绝截断父级标记、非 UTF-8 跳过） | — |
| `test_readme_claims.py` | Gate | README 声明与实际代码/性能基准一致性校验 | — |
| `test_md_python_imports.py` | Gate | tracked md 的 python 围栏只解析不执行，其中 `myrm_agent_harness` 的 import 经 `scripts/import_resolvability_engine` 静态解析（模块与名称须存在）；含 harness import 却无法解析的围栏同样判错；自带缺失模块/缺失名称/不可解析围栏的检测器自证，防退化为 no-op；只校验 import，不校验调用签名 | — |
| `test_core_dependencies.py` | Gate | core vs optional/dev 分层：4 项 optional-only 包不得回 core；uv.lock core 与 pyproject 严格对齐；`litellm` 不得出现在任何依赖表、uv.lock 或 src/tests/scripts/benchmarks 的 import 里（含检测器正反例）；uv.lock 只解析自 PyPI 本身（registry 与下载主机），镜像源生成的 lock 被拒（失配或被拒时运行 `UV_DEFAULT_INDEX=https://pypi.org/simple uv lock`） | — |
| `test_orchestration_registry_parity.py` | Gate | `tool_registry_config` 与 orchestration SSOT 对齐（hook / signal 命名回归） | — |
| `test_ruff_security_rules.py` | Gate | ruff S（security/bandit）规则保持激活，误报抑制不回归 | — |
| `test_skill_analyze_tool_removed.py` | Gate | `skill_analyze` Agent tool 包不得存在（Curator GUI 为 SSOT） | — |
| `test_skill_embedding_removed.py` | Gate | 技能侧三处（curator 聚类与相似度阈值、技能搜索的 embedding 一半、创建期相似度检查）不得出现 embedding / 语义相似度实现：按词扫描范围内的代码、注释、docstring 与同目录架构文档，被删文件不得回归 | — |
| `test_ssrf_single_source.py` | Gate | SSRF 校验仅允许位于 `core/security/guards`，禁止散落 | — |
| `test_browser_screenshot_single_exit.py` | Gate | AST：浏览器工具包里只有 `toolkits/browser/utils/page_screenshot.py` 可以触到截图原语（`.screenshot` 属性、CDP `Page.captureScreenshot`），其余入口（动作前后基线与核验、观察窗、接管、录制、抽取）一律经它的时限与同页单飞；自带检测器正反例，并钉住出口自身仍在调用 `.screenshot`，防门禁因出口被改名而空转 | — |
| `test_tool_catalog_product_id.py` | Gate | `tool_catalog` product_id 须派生自已有 group SSOT | — |
| `test_tool_layer_boundary.py` | Gate | harness 与 external tool 层 SSOT 边界 | — |
| `test_tool_prompt_placement.py` | Gate | harness tool invoke 规则须留在 tool schema | — |
| `test_component_snapshot_bounded_diff.py` | Gate | 4 大核心组件快照与有界差分门禁（Prompt Cache 前缀稳定性） | — |
| `test_no_web_corpus_regression.py` | Gate | `web_corpus` / `corpus=web` 不得出现（静态守卫） | — |
| `test_tool_env_dependency_correlation.py` | Gate | Tool 宿主环境依赖双向映射与探针健康门禁 | — |
| `test_pytest_warning_gate.py` | Gate | Pytest 零告警容忍（Zero-Warning / filterwarnings = error）CI 门禁 | — |
| `test_xdist_worker_cap.py` | Gate | `pyproject.toml` addopts 里的 `--maxprocesses` 封顶：进程内用 `pytester.parseconfig` 解析仓库真实 ini，再调用 xdist 自己的 `pytest_cmdline_main` 读出实际要启动的 worker 数（不起子进程，约 0.2 s/项）：显式 `-n N`（N 大于封顶）仍只启动封顶数；显式 `--maxprocesses` 放宽后随之放宽；`-o addopts=` 清空后封顶消失（说明探针对封顶敏感，也记下已知的绕过方式）。xdist 只对 `-n auto` 与 `-n logical` 承诺该选项，封顶显式 `-n N` 是其当前实现行为，所以用运行时探针而不是 grep 配置。每个 worker 是独立 Python 进程，内存随 `-n` 增长（实测一次 `-n 10` 常驻约 12 GiB） | — |
| `test_toolkits_llms_media_layout.py` | Gate | LLM 媒体理解归属 `toolkits/llms/`，禁止顶层平铺 | — |
| `test_prompt_token_budget_gate.py` | Gate | Turn-1 默认工具集与系统提示词 Token 预算上限与压缩比 CI 门禁 | — |
| `test_tool_wire_budget_gate.py` | Gate | Turn-1 默认工具集的线上真实 Token 上限：以 `tool_bind_kwargs` 的真实产物（转换并按模型规整后的 function 载荷，含参数 schema）计量，补上描述门禁看不到的参数 schema 一块；除总量外每个工具另有单工具上限（未登记的工具不得超过默认 500，重工具各登记约高出实测 4% 的上限，防止一个工具膨胀被另一个缩小抵消）；另守「默认工具全部绑定成功」（失败会被静默跳过而藏起成本）与「估算器不低估线上」 | — |
| `test_command_log_masking.py` | Gate | AST：`src/` 内日志调用不得直接引用名字里带 `command` / `cmd` 一词的变量，须经 `command_preview` 或 `redact_command_line`；按名字拦截，是绊线而不是证明；允许清单以 `路径::函数::变量` 登记且过期条目报错；自带检测器正反例 | — |
| `test_file_tools_take_no_command_parameters.py` | Gate | 三个文件工具（read / write / edit）的参数 schema（含嵌套对象与 `$defs`）里不得出现名字以 `command` / `cmd` / `script` 收尾的参数：权限引擎按工具类别评级而不读参数，文件工具若带一个命令参数，shell 文本就会在文件工具的评级下绕过 bash 工具的审批、代码执行策略与预检；文件工具需要执行的命令走 bash 工具；按名字拦截，是绊线而不是证明；自带检测器正反例 | — |
| `test_framework_public_surface.py` | Gate | AST：`src/` 只经框架公开的面接触 LangChain / LangGraph——① 禁止就地改写框架对象（在非自有对象上替换框架方法、改写框架类的属性、重赋 `__class__`），须改用中间件钩子或 `request.override(...)`；② 导入的名字须列在其模块的 `__all__` 里，无 `__all__` 的模块须登记在 `ACCEPTED_MODULES_WITHOUT_ALL`（登记项无人导入或模块已有 `__all__` 即报错）；③ 禁止读 `__pregel*` / `__langgraph*` 私有配置键，暂无公开替代者登记在 `KNOWN_PRIVATE_KEYS`（读取消失而条目仍在即报错）；不覆盖框架递给我们的对象上的属性访问与运行时拼出的键；自带三类检测器正反例，防退化为 no-op | — |
| `test_framework_dependency_bounds.py` | Gate | `pyproject.toml` 里每个 LangChain / LangGraph 系依赖须同时声明 `>=` 下限与 `<` 上限（每周金丝雀安装的正是这些声明）；自带规则正反例 | — |
| `test_unicode_normalize_guard.py` | Gate | AST：`src/` 内除 `utils/unicode_normalize.py` 外不得使用 `unicodedata.normalize`（含模块别名与按名导入）——它在 CPython 3.11.15 与 3.13.13 上对一长串连续的组合符号做二次方的排序，几万个叠加符号就能让解释器停几秒（3.13.15 不会）；一律改走 `normalize`（先把文本转成 Stream-Safe 格式再规整）；自带检测器正反例 | — |

## 运行

```bash
pytest tests/architecture/ -m "architecture and not slow"
pytest tests/architecture/test_distribution_packaging.py -m "architecture and slow"
uv run python scripts/check_fractal_docs.py
uv run python scripts/validate_arch_inventory.py --root src/myrm_agent_harness
uv run python scripts/check_file_line_limit.py
```
