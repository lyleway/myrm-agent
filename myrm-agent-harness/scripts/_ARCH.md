# scripts/ 模块架构

## 架构概述

Harness 仓维护脚本：框架-业务边界 enforcement、PyPI 发布校验、compiled-core 构建与 tool registry 校验。详见 [ARCHITECTURE.md](../ARCHITECTURE.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
| --- | --- | --- | --- |
| `boundary_check.py` | 核心 | CLI：全量/增量扫描 `src/myrm_agent_harness/` 非法跨层 import | ✅ |
| `boundary_config.py` | 核心 | 白名单前缀、禁止前缀、允许路径配置 | ✅ |
| `boundary_engine.py` | 核心 | AST 静态/动态 import 检测引擎 | ✅ |
| `build_core.py` | 核心 | compiled-core 构建（平台键的 CPU 必须等于构建机 CPU）+ wheel 后 inline artifact verify | ✅ |
| `build_release_wheel.py` | 核心 | 发布 wheel 组装 + strip 后 inline artifact verify | ✅ |
| `sync_distribution_metadata.py` | 核心 | 从 `core_manifest.yaml` 再生成 `runtime/install_guard` codegen 产物与 compiled-core pin | ✅ |
| `sync_model_catalog.py` | 辅助 | 把社区模型价格表并入内置模型目录快照：按键取并集（上游仍列出的模型整条以上游为准，上游不再列出的模型保留最后一条记录），输出新增/更新/保留/丢失窗口或价格的审阅清单；上游保留的键少于快照一半时拒绝写入（表格式变了而不是被裁剪）。发布前运行并提交 diff | ✅ |
| `check_package_root_layout.py` | Gate | 包根禁止平铺实现模块（仅允许 `__init__.py`）；`tests/` 根禁止散落测试模块（仅允许 `__init__.py` / `conftest.py`）；回归 legacy 平铺文件名 | — |
| `assemble_production.py` | 辅助 | 生产包组装 | ✅ |
| `verify_release_tag.py` | 辅助 | tag 与 `project.version` 一致性校验 | ✅ |
| `fresh_install_smoke.py` | 辅助 | 干净安装冒烟 CLI：把已构建的 wheel 装进空 venv，先不带 extra（委派工具包可导入，向 ACP 后端委派的回合以错误事件说明要装 `acp` extra），再带 `acp` extra 装入后向桩 ACP 代理委派一回合并读到流式回答，并把 `README.md` 里标记的委派示例原样运行（示例改坏即红）；以 `-I` 运行驱动，仓库源码不会混进导入；`harness-test.yml` 的 `fresh-install` 作业调用，单元测试在源码树里装满全部 extra，看不见 extra 漏声明或 wheel 漏模块 | ✅ |
| `fresh_install_smoke_driver.py` | 辅助 | 干净安装冒烟在空环境内运行的驱动：只依赖已装 wheel 与标准库，写法即独立使用者的写法（注册后端、跑一回合、读事件），按阶段断言事件序列；契约之外的 ACP 命令（桩代理）靠声明 `ask_mode` 在 `safe` 下运行，不声明就被拒绝并点名 `ask_mode`；`stub-turn` 阶段还取出 README 里 `<!-- fresh-install-smoke: runs this example -->` 之后的 python 代码块执行，对桩代理调用其中的 `delegate`：回答流式到达，且它的只读策略拦下改文件 | ✅ |
| `framework_requirements.py` | 辅助 | 读取 `pyproject.toml` 里 LangChain / LangGraph 系依赖的区间：`--floor` 输出最低版本、`--latest` 输出完整区间（每周框架金丝雀据此安装）、`--check` 在缺下限或上限时失败 | ✅ |
| `verify_pypi_publish.py` | 辅助 | PyPI 发布后索引校验（6 core 必选；musl 已索引则必选） | ✅ |
| `validate_pypi_wheels.py` | 辅助 | wheel 数量/版本 + zip artifact 校验 | ✅ |
| `publish_pypi_rc1.py` | 辅助 | RC 发布脚本 | ✅ |
| `bootstrap_pypi_core_upload.sh` | 辅助 | core extra 首次上传引导 | ✅ |
| `tool_registry_config.py` | 辅助 | Tool registry 扫描配置 | ✅ |
| `tool_registry_engine.py` | 辅助 | Tool registry 扫描引擎 | ✅ |
| `tool_registry_models.py` | 辅助 | Tool registry 数据模型 | ✅ |
| `validate_tool_registry.py` | 辅助 | Tool registry CI 校验（注册一致性 + 治理覆盖门禁：遍历注册内置全集 / 权限类型矩阵 / EXPLICIT_MCP_FALLBACK 第三态 / DYNAMICALLY_RESOLVED_TOOL_NAMES SSOT 消费 / BUILTIN↔注册双向一致性 / RULESET_COVERAGE_WHITELIST 双向一致性（stale+orphan）/ EXTERNAL server-managed 标注 / safety / canonical 参数 / forbidden legacy terms（bindmode、catalog_invoke、delegate_to_agent_tool、profile seed 内 delegate_agent 权限键）；`--json` 输出覆盖矩阵，矩阵含 `whitelist_orphan` 标注使 orphan 声明对审计报表可见） | ✅ |
| `validate_arch_inventory.py` | 辅助 | `_ARCH.md` 文件清单表格 vs 同级 `.py` 一致性校验（仅解析表格行）+ `--md-refs` 全仓 markdown 路径引用真实性校验（反引号 span 与内联链接 `[label](path)` 统一管道；显式相对路径 / 跨仓 alias / harness 模块快捷三态解析，渐退剥离 symbol 后缀；`--root` 仓根或 server 仓等跨仓扫描仅跑 md-refs，不跑表格）+ `--repo-refs` 品牌仓文档引用的代码路径存在性校验（品牌仓未 checkout 时 SKIP） | ✅ |
| `md_ref_validator.py` | 辅助 | md 引用校验核心：`scan_md_refs` / `_extract_md_refs` / `_resolve_md_ref` / 反引号 span 与内联链接统一解析（内联链接额外校验带扩展名的裸文件名如 `[x](other.md)`，反引号保留 `/` 门槛以免误判 prose）/ 渐退 symbol 剥离（拒绝截断到 `../..` 等父级标记）/ 源码根自动发现（harness `src/myrm_agent_harness`，server `app/`，跨仓快捷引用按被扫描仓识别）/ 无扩展名引用探测 TS·JS 源扩展名 / 导入规格表按首列源文件目录锚定 / `{placeholder}` 符号行跳过 / 非 UTF-8 文档跳过 / 白名单（`eval/_ARCH.md` 候选决策表、`prebuilt_skills/` 运行时产物、本地台账 `*_BUGFIX_LOG.md`），被 `validate_arch_inventory.py` 复用 | ✅ |
| `check_fractal_docs.py` | 辅助 | 分形文档门禁 CLI：目录 `_ARCH.md` 覆盖（`--no-stub` 守卫 `api/`）+ IOP 头 baseline（`--strict-headers`，`fractal_header_baseline.txt`）+ 文件头 `[INPUT]` 引用须指向真实存在的模块（总是运行，无 baseline）；退出码按位累加（1 头 / 2 缺 `_ARCH.md` / 4 stub / 8 悬空引用） | ✅ |
| `fractal_input_refs.py` | 辅助 | `[INPUT]` 引用可解析性引擎：只校验一方引用（首段是包内某个目录或模块名），点路径去掉前导点与可选包名后须是真实模块或目录点路径的后缀（头部可省略前缀包，故 `cost_engine` 与 `token_economics.cost_engine` 都指向 `utils/token_economics/cost_engine.py`，`utils.cost_engine` 不行）；stdlib 与同名第三方根（`acp`、`mcp`）放行；无 baseline、无逐条白名单；只依赖标准库，pre-commit 的系统 `python` 即可运行 | ✅ |
| `check_file_line_limit.py` | 辅助 | 单文件行数 baseline 门禁（>500 行须登记且不可增长）；`--incremental` 仅扫描 git 变更文件（pre-commit），无 git 时回退全量 | ✅ |
| `ci_stall_guard.py` | 辅助 | CI 单测的停滞守卫：包住 pytest 并把输出同时写入日志；命令静默超过 `--stall-seconds`（默认 600 秒，大于 pytest-timeout 的 300 秒）即记录进程树、各线程状态与内核等待点、负载 / 内存 / 压力，向每个 Python 进程发 `SIGUSR1` 取全部线程栈（由 `tests/conftest.py` 的 `pytest_configure` 注册 faulthandler），再杀进程组并以 124 退出；运行期间每 `--sample-seconds` 输出一行 `[ci-sample]`；收到 SIGTERM（runner 取消）时一并结束命令；诊断行不重置静默计时 | — |
| `check_test_source_assertions.py` | 辅助 | 测试源码文本断言门禁：以 `ast` 识别「读 `.py` 源码 + 断言字符串包含」写法，强制改用语法树断言，使断言不受格式化换行影响；`--incremental` 供 pre-commit 使用 | ✅ |
| `check_module_coverage.py` | 辅助 | 每模块覆盖率下限门禁：读取 `.coverage` 数据，对 `COVERAGE_FLOORS` 登记的模块逐个校验执行率，不嵌套执行 pytest | ✅ |
| `check_module_reachability.py` | Gate | 模块可达性门禁 CLI：harness 包除公开面 `api/` 外每个顶层目录下的 Python 文件（单元）必须有生产消费者（本包或 server 树的存活代码）；`--server` 以同一引擎审计 server 树自身单元（`--server-root` 指定 `app/` 目录，`channels/providers/`、`startup/` 因按名称加载/由树外 `run.py` 导入而作为根，`channels/` 的其余目录照常审计）；harness 侧 `toolkits/browser/domain_skills/builtin/` 的数据脚本由 `DomainSkillStore` 按目录加载而非 import，同样作为根；无白名单、无 baseline；server 树缺失时显式输出 `NOT EVALUATED`（`--require-server` / `--server` 则失败）；`--base REV` 为差分模式（详见 `module_reachability_diff.py`）：harness 包、server 树与 `pyproject.toml` 都取自基线，基线无法确立（含输入在 git 树之外）时退出码 2。CI（`server-architecture.yml` → `run_architecture_gates.sh`）以 PR 目标分支或 push 前的提交为基线，harness 与 server 各跑一次差分；整树仍有存量死单元，故 CI 只跑差分模式 | ✅ |
| `module_reachability_engine.py` | Gate | 可达性静态引擎：单元 = 顶层目录下的单个 `.py` 文件（`__init__.py`、`__main__.py`、包根文件不是单元）；hub 再导出解析（含 lazy 表、子树 exporter 回退，以及模块级 `from X import *` 垫片把名字转发到定义处）与可达闭包；`root_dirs`（默认 `api/`，按 `/` 分隔的路径前缀匹配）、包根模块、`__main__.py`、带 `if __name__ == "__main__"` 块的模块（`python -m` 可执行入口）、`[project.scripts]` 为根；`_generated/` 目录整体跳过（生成清单列出整个目录的模块，计入证据会让它们全部存活）；server 树作为 `Consumer` 以同一引擎分析，仅其根与由根可达的单元计为消费者，死 server 单元不会让 harness 单元存活 | ✅ |
| `module_reachability_facts.py` | Gate | 可达性逐文件证据抽取：以全限定点路径引用建模（导入路径、导入后加载的名字、模块属性链、点路径字符串、`module:attr`）；hub 内 `from .x import Y` 再导出/别名不算使用，hub 内裸 `import a.b.c`（副作用注册）算消费者；普通模块的 `from X import *` 来源记入 `stars`，供引擎沿垫片转发名字；`api/` 与包根 `__init__.py` 为公开面 | ✅ |
| `module_reachability_diff.py` | Gate | 可达性门禁的差分模式（`check_module_reachability.py --base REV`）：以 `git merge-base HEAD REV` 为比较基线；调用方声明分析读取的全部输入（harness 包、server 树、`pyproject.toml`），按仓库相对布局用 `git archive` 在临时目录重建基线，分析回调经 `Locate` 读取它们，使基线与当前以同一规则、同一版本的全部输入分析（入口点与 server 消费者也取自基线，删除某单元的最后一个 server 消费者会被识别）；只对「工作树（含未跟踪文件）里已死、基线时不死」的单元失败，基线时就已死的存量不计，故仅在干净检出（CI）下结论等同于已提交改动；无 baseline 文件、无白名单；非 git 树、未知或形似选项的 REV、无共同祖先、输入缺失或位于 git 树之外一律抛 `BaseUnavailableError`，由 CLI 以退出码 2 失败（fail-closed，绝不静默通过） | ✅ |
| `check_import_resolvability.py` | Gate | 导入可解析性门禁 CLI：每条一方 import（含函数内、`try/except` 内、`TYPE_CHECKING` 内）必须指向真实存在的模块，`from M import N` 的 `N` 必须是子模块或 `M` 导入时绑定的名字；无白名单、无 baseline；`--package NAME=DIR` 与 `--scan NAME` 可把 server `app/` 树对照 harness 源码检查；`--incremental` 仅在 harness `.py` 变更时运行（pre-commit）；解析失败的文件与空扫描显式报错而非放行 | ✅ |
| `import_resolvability_engine.py` | Gate | 导入可解析性静态引擎：一次索引各根包全部模块的导入期符号（定义、赋值、`for`/`with` 目标、import 绑定、`__all__`、`import *` 再导出）；带模块级 `__getattr__` / `globals()` 改写的动态命名空间与无法解析的文件一律放行其名字，只报能证伪的导入；跨根解析、仅对 `scan` 根报告 | ✅ |
| `file_line_baseline.txt` | 辅助 | legacy 大文件 grandfather 清单：允许 >500 行但不得超过登记行数；拆分至 ≤500 后移除 | — |
| `fractal_header_baseline.txt` | 辅助 | 允许暂缺 IOP 头的 legacy 路径清单（相对 `src/`）；新文件不得加入 | — |
| `detect_blocking_io.py` | 辅助 | 阻塞 I/O 检测 | ✅ |
| `measure_turn1_token_inventory.py` | 辅助 | Turn-1 bind_tools token 成本测量（tiktoken planning SSOT） | ✅ |
| `measure_tool_schema_tokens.py` | 辅助 | Tool Description + JSON Schema Parameters 细粒度 token 成本测量与导出 | ✅ |
| `update_component_snapshots.py` | 辅助 | 更新 `tests/architecture/test_component_snapshot_bounded_diff.py` 所用的核心组件快照基线 | ✅ |

## 边界 enforcement 用法

```bash
python scripts/boundary_check.py              # CI 全量
python scripts/boundary_check.py --incremental  # pre-commit 增量
python scripts/boundary_check.py --fix          # 自动注释违规 import
python scripts/check_fractal_docs.py            # 目录 _ARCH 覆盖 + [INPUT] 引用可解析
python scripts/check_fractal_docs.py --strict-headers --header-baseline scripts/fractal_header_baseline.txt --no-stub
python scripts/check_file_line_limit.py --baseline scripts/file_line_baseline.txt
python scripts/check_file_line_limit.py --incremental  # pre-commit: changed files only
python scripts/validate_arch_inventory.py --root src/myrm_agent_harness
python scripts/validate_arch_inventory.py --root . --md-refs          # 仓根（含顶层文档）引用校验
python scripts/validate_arch_inventory.py --root ../myrm-agent/myrm-agent-server --md-refs  # 跨仓扫描
python scripts/check_test_source_assertions.py            # 全量扫描 tests/
python scripts/check_test_source_assertions.py --incremental  # pre-commit: changed tests only
python scripts/check_module_coverage.py --data .coverage  # 需先以 --cov 产出覆盖率数据
python scripts/check_module_reachability.py               # 全量：harness 每个单元须有生产消费者
python scripts/check_module_reachability.py --base origin/main  # 差分：仅拦截本次改动新留下的无消费者单元（CI：harness 与 server 各一次；基线取 merge-base，无法确立则失败）
python scripts/check_module_reachability.py --server      # server 树自身单元（--server-root 指定 app/；CI 以 --base 差分模式调用）
python scripts/check_module_reachability.py --json        # 机器可读（死单元 / 仅 server 消费单元）
python scripts/check_import_resolvability.py              # 全量：每条一方 import 须指向真实模块与名字（CI）
python scripts/check_import_resolvability.py --incremental  # pre-commit：仅 harness 源码变更时运行
python scripts/check_import_resolvability.py \
    --package myrm_agent_harness=src/myrm_agent_harness \
    --package app=../myrm-agent/myrm-agent-server/app --scan app   # server 树对照 harness（server CI 调用）
```

Pre-commit runs `validate_arch_inventory.py` via hook `harness-arch-inventory-check` and `check_file_line_limit.py` via hook `harness-line-limit-check`, `check_test_source_assertions.py` via hook `harness-test-source-assertion-check`, and `check_import_resolvability.py` via hook `harness-import-resolvability-check` (see `.pre-commit-config.yaml`). CI runs the import gate in `myrm-agent/.github/workflows/harness-boundary.yml`; the server repo runs it against its own `app/` tree from `scripts/ci/run_architecture_gates.sh` whenever the harness source sits beside it.

## File line grandfather 策略

`check_file_line_limit.py` 与 `file_line_baseline.txt` 配合实现**渐进式行数治理**：

| 文件类型 | 规则 |
|----------|------|
| 未登记的新 `.py` | 不得超过 500 行 |
| baseline 登记的 legacy `.py` | 不得超过 baseline 中的行数上限（禁止变胖） |
| 拆分后 ≤500 行 | 从 baseline 移除条目 |

登记格式：`myrm_agent_harness/.../module.py<TAB>当前行数`（路径相对 `src/`）。CI 见 `tests/architecture/test_file_line_limit.py`。

性能基线见 `benchmarks/bench_boundary_detection.py`。

## 模块依赖

- **扫描目标**：`src/myrm_agent_harness/`
- **配置**：`boundary_config.py`（`ALLOWED_FRAMEWORK_PREFIXES`、`BANNED_PREFIXES`、`ALLOWED_PATHS`）
- **CI / pre-commit**：与 `tests/` 边界测试套件联动；`check_fractal_docs.py` 与 `tests/architecture/test_check_fractal_docs.py`、`tests/scripts/test_fractal_input_refs.py`；`server-architecture.yml` 在涉及 `myrm-agent-harness/scripts/**` 等路径的 push main 与 PR 上运行 `validate_arch_inventory.py`、`check_import_resolvability.py`、`check_module_reachability.py`（由 server 的 `tests/architecture/test_ci_workflow_policy.py` 守卫）
