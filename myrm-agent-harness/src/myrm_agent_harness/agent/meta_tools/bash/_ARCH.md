# bash/

## Overview
Bash tool module.

## Bash Python routing (SSOT)

| Need | Use | Do not use |
|------|-----|------------|
| Single tool call | Native LangChain tools (`file_read_tool`, …) | bash / `myrm_tools` |
| MCP batch script | `from skills.* import …` | `myrm_tools` |
| Cross-bash persistence | `/workspace` JSON files / `file_write_tool` | Paste JSON into chat / `myrm_tools` |
| Long-script progress | `MYRM_PROGRESS` echo (see `_tool/tool_description.py`) | `myrm_tools.notify` |
| Orchestration spawn/notify | Dynamic Workflow → `myrm_tools.*` | Regular bash |

## Directory Layout

```
bash/
  __init__.py                    # 包门面（对外公共符号聚合出口）
  _ARCH.md                       # 本文件：域级入口文档
  bash_code_execute_tool.py      # 门面：bash 工具 LangChain 工厂
  bash_process_tools.py          # 门面：bash 后台进程管理工具工厂（schema/能力校验/分发）
  _executor/                     # 执行器域（聚合根 + mixins + 会话管理）
  _tool/                         # bash 工具能力域（描述/格式化/语义/多模态/监听/存储输出流告知/失败转 ToolError/进程工具处理器）
  _compression/                  # 输出压缩域（语义压缩/eviction/声明式过滤）
  _security/                     # 安全域（执行前预检）
  _background/                   # 后台任务域（registry/ledger/spill/progress）
  scripts/                       # 每条 bash 命令（前台与后台作业）前置的注入头 resilience_init.sh（非交互默认值、包管理器环境注入、GitHub 凭证助手（token 只随前台命令送达，后台作业没有）、无身份沙箱的提交身份兜底）
```

## File & Submodule Index

### 根：门面

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | 包门面：聚合导出 5 个公共符号（`BashExecutor`、两个 tool 工厂、工具名常量、`BashExecutionError`）。 | — |
| `_tool/tool_description.py` | Internal | 静态缓存稳定的工具描述 `TOOL_DESCRIPTION_EN` / `TOOL_DESCRIPTION_ZH`（合并/OBSERVATION 规则）。 | ✅ |
| `bash_code_execute_tool.py` | Core | `create_bash_code_execute_tool` LangChain 工厂；静态工具描述 + OS hint；把这次运行的路径区域（运行上下文里 `SecurityConfig` 的 `path_policy`）交给 BashExecutor；preflight ``ToolError`` 保留 ``guardrail_blocked``；游离 ``&`` 守卫只管 shell 会读的命令（Python 源码里的 ``a & b`` 是位运算；自动让出的 build/test 命令仍是 shell）；自动让出的命令在窗口内结束时，返回里已含完整结果，同样向唤醒处理器报告「已读」；被存下的输出流经 `_tool/evicted_emit.py` 告知 UI，失败路径交 `_tool/failure.py` 生成 `ToolError`（``BashExecutionError`` 的修复提示、错误类别与被存下的输出流都经它保留）。 | ✅ |
| `bash_process_tools.py` | Core | 统一 ``bash_process_tool``（actions list/output/kill/wait/write_stdin/submit_stdin/close_stdin）。schema 的 `max_lines` 与 `timeout_seconds` 上限和描述里的数字取自 `_background/types.py` 的 `OUTPUT_RING_LINES`、`WAIT_MAX_SECONDS`、`INPUT_WAIT_IDLE_SECONDS`（`wait` 上限低于执行器给 `bash*` 工具的 120 s 截止，超过截止的调用会被切断并重试）。顶部描述（中英同步）说明自动转后台入口、`output` 立即返回、`kill` 的升级、`output` / `wait` 返回的 `partial_line`（作业运行时未结束的最后一行，通常是提示），并且是 `waiting_for_input` 处置规则（`partial_line` 或最新输出是个问句、或命令本应提问时 `submit_stdin` 应答，否则忽略）的唯一静态出处；执行工具的描述只列动作名并指向它。后台任务按会话归属，委派的子 Agent 与父共用会话，所以 kill / write_stdin / submit_stdin / close_stdin 在工具内部检查能力句柄的 EXECUTE（与启动任务的 `bash_code_execute_tool` 同一权限）：只读子 Agent 能 list / output / wait 父的任务，不能对其发信号或写 stdin。`kill` 的结果如实说明停止的效果：任务进程组内是否发现还有进程仍在运行（metadata 的 `leftover_processes`；Windows 无法列出进程组，只说发出了什么信号）；对已结束但留有后台进程的任务，`kill` 停的是它留下的进程，`list` / `output` / `wait` 的结果带 `leftover_processes`（大于 0 时才出现）。 | ✅ |

### `_executor/` 执行器域

| File | Role | Description |
|------|------|-------------|
| `_executor/_ARCH.md` | Doc | 执行器域架构文档。 |
| `_executor/executor.py` | Core | BashExecutor 聚合根（DI 编排，MRO: Execute → Background → Prepare → Context），持有这次运行的路径区域。 |
| `_executor/execute_mixin.py` | Core | 同步 execute() 编排；stdout/stderr 对称 eviction；失败路径双流落盘。 |
| `_executor/background_mixin.py` | Core | 后台进程 spawn（与前台命令同一起跑目录，命令里的 `/workspace` 与前台一样换成该目录（目录名带空格或 shell 元字符时加引号），由平台自己的 bash 读命令，前面带与前台同一份注入头；没有 bash 的宿主由 `sh` 读不带头的命令）+ 裸尾 `&` 剥离；启动前与前台同判：文本层 BLOCK（`analyze_command`）与路径、域名层（`validate_bash_command`）。 |
| `_executor/prepare_mixin.py` | Core | MCP proxy（`CallerScope` 带这次运行的路径区域与 `RunnableConfig`）、代码类型检测、保存脚本路由（该脚本不得调用 MCP 工具）、Python 程序前置 `cd` 离开工作区根时拒绝、技能 staging。 |
| `_executor/context_mixin.py` | Core | ExecutionContext 构建、OAuth issuer 作用域、事件日志。 |
| `_executor/constants.py` | Internal | 共享常量（MCP 超时下限）。 |
| `_executor/workspace_manager.py` | Core | 工作区薄委托（懒加载绑定存储根）。 |
| `_executor/skill_workspace_manager.py` | Core | 技能文件 staging 路径解析与还原（`pristine=True`）。 |
| `_executor/mcp_citation_handler.py` | Core | MCP Metadata Extractor。 |
| `_executor/event_logging.py` | Internal | 命令执行事件日志（命令经 `core/security/redact` 的 `redact_command_line` 脱敏，输出经共享脱敏器，再分类；对齐 red team 回归防护）。 |
| `_executor/error.py` | Core | 结构化 BashExecutionError，携带 stdout/stderr eviction 引用。 |
| `_executor/auto_yield.py` | Core | 前台白名单命令超时自动后台化。 |
| `_executor/command_classifier.py` | Core | 命令分类器（READ/WRITE/DANGEROUS/NETWORK/GIT/SEARCH/PYTHON）。 |

### `_tool/` bash 工具能力域

| File | Role | Description |
|------|------|-------------|
| `_tool/_ARCH.md` | Doc | 工具能力域架构文档。 |
| `_tool/tool_description.py` | Internal | 静态缓存稳定的工具描述 `TOOL_DESCRIPTION_EN` / `TOOL_DESCRIPTION_ZH`（合并/OBSERVATION 规则）。 |
| `_tool/formatting.py` | Core | 输出压缩编排/截断/脱敏/wrapping；消费压缩域 `BASH_OUTPUT_MAX_CHARS`，硬截断的头部停在私钥里时由 `close_open_key` 收口；`read_exit_code()` 读回工具写入的退出码（包出口导出，完成验证门使用）。 |
| `_tool/exit_semantics.py` | Core | Exit-code 语义解释。 |
| `_tool/terminal_hints.py` | Core | 输出模式故障自愈诊断与伪成功（Masked Success）防护。 |
| `_tool/helpers.py` | Core | BashInput schema、OS hint、上下文恢复；`resolve_skill_storage_paths` 把技能的存储键（相对存储根）解析成宿主机绝对目录供暂存复制，本地技能的绝对目录原样保留。 |
| `_tool/multimodal.py` | Core | Vision ContentBlock 内联返回。 |
| `_tool/background_listeners.py` | Core | 后台 spawn ptc_notify 监听与退出分类。 |
| `_tool/evicted_emit.py` | Core | 把被整份存下的 stdout / stderr 告知 UI；成功路径带预览（只对 stdout），失败路径不带，某条告知出错只记警告。 |
| `_tool/failure.py` | Core | `build_failure_error`：异常变成交给模型的 `ToolError`，`BashExecutionError` 另带修复提示、错误类别和输出模式诊断。 |
| `_tool/process_handlers.py` | Core | `bash_process_tool` 各 action 的处理器；登记表没有的 pid 按台账如实回答；`kill_report` 如实说明停止效果。 |

### `_compression/` 输出压缩域

| File | Role | Description |
|------|------|-------------|
| `_compression/_ARCH.md` | Doc | 输出压缩域架构文档。 |
| `_compression/constants.py` | Internal | 压缩域常量：`BASH_OUTPUT_MAX_CHARS` 字符截断阈值单一事实源。 |
| `_compression/output_compressor.py` | Internal | 命令感知语义压缩入口（双引擎：硬编码 + YAML 声明式）；eviction preview 幂等跳过。 |
| `_compression/compressors.py` | Internal | 10 个具体命令压缩器（git/ls/test/install/docker/build/compiler）。 |
| `_compression/log_compressor.py` | Internal | 日志流去重兜底；非日志形状的输出（文件清单、grep、JSON 转储）原样通过。 |
| `_compression/output_eviction.py` | Internal | 大输出即时落盘 + 智能预览 + footer；预览停在私钥里时先收口，footer 的读回行号取自源文本。 |
| `_compression/builtin_filters.yaml` | Config | 内置声明式过滤器（terraform/make/rsync/docker-pull）。 |

### `_security/` 安全域

| File | Role | Description |
|------|------|-------------|
| `_security/_ARCH.md` | Doc | 安全域架构文档。 |
| `_security/preflight_checks/` | Internal | 执行前安全预检：URL 外泄、敏感路径（凭据读写皆拦；只读证据目录与 Goal 保护路径仅拦写，与文件工具共用规则）、工作区破坏性命令拦截、myrm_tools 守卫、交互检测、包注册表校验。 |

### `_background/` 后台任务域

见 [_background/_ARCH.md](_background/_ARCH.md)。

## Decisions Not Taken

Each row was weighed against measurements and left as it is; reopen only on the stated condition. The model-visible texts have their own table in [_tool/_ARCH.md](_tool/_ARCH.md).

| Not done | Why | Reopen when |
|----------|-----|-------------|
| A separate Python execution tool | One tool routes both because MCP skill code (`skills.*`) needs the Python wrapper behind the same entry. The price is that routing must be right, which the syntax-tree reader (`python_program`, `python_evidence`) and its routing spec carry (`tests/toolkits/code_execution/test_command_routing_cases.py`, three documented limits). | PTC stops being a default capability, or routing keeps misjudging commands the reader cannot be taught. |
| A cache for the routing verdict, or a parse cap above 32,768 characters | A typical command routes in about 0.03 ms (median over 1,400 commands), so a cache buys nothing and adds state. Parsing runs on the event loop, so text over the cap is judged by its first line alone: dense statements of 128 KB cost 5.8 ms with the cap and 228 ms for the parse alone without it, and text just under the cap about 51 ms (Apple Silicon laptop under load, 2026-11-30). | A stall is measured on real commands, or the parse leaves the event loop. |
| A lint that requires `stdin=` on every subprocess call | Calls without it have no control channel and no measured block. Only the calls with a channel or a measured block were fixed: the persistent shell's command block reads `/dev/null`, the Python subprocess gets `DEVNULL`; a background job's stdin is the channel `bash_process_tool` writes to. | A subprocess call on the bash path is found blocking on the host's stdin. |
| A path-guard exemption for words that start with `/` but are a program's own syntax (an `awk` regex like `/^code=/`, `sed -n '/x/p'`, a `grep` pattern) | Such a word cannot be told from a path without knowing, per program, which argument holds program text: more complexity than a 0.25% false-refusal rate is worth (21 of 8,298 bench bash calls, 2026-11; the awk case is still refused on 2026-11-30). Writing the pattern without the leading `/` passes; the behaviour is documented in `agent/security/SECURITY_SYSTEM.md`. | A read outside the workspace through such a pattern is found, or the false-refusal rate on real traffic is material. |
| A pre-check that refuses a trailing `&` on a foreground command | None occurred in bench runs (0 of 6,112 execution calls), while a mid-command `&` was refused 35 times and 34 of those runs then switched to `run_in_background`. The trailing form still returns at once and leaves a job `bash_process_tool` cannot list (2026-11-30: `sleep 6 > /dev/null 2>&1 &` returns in 0.15 s, `list` shows none), but refusing it would also stop a legitimate `cmd &` that returns immediately, and rewriting it would change the command's meaning. | An orphaned service holds a port, or a user reports a process that cannot be stopped. |
| Editor variables (`GIT_EDITOR`, `GIT_SEQUENCE_EDITOR`, `EDITOR`, `VISUAL`) pinned to `true` for background jobs | Nothing to fix at the measured scale: no `git` command among 656 background calls of 14,690 bench bash calls (about 0.02% of all calls as the rule-of-three upper bound), and the 35 commands of a 10,400-command real corpus that might open an editor all carried `-m` or `--no-edit`. A stop costs one background slot for a while, not data. The pager is pinned (`PAGER` and `GIT_PAGER` to `cat`) because a background `git log` on a PTY waits for a key. | A background job is seen stopped at a git editor (it happens when the host `TERM` is a real terminal, or `EDITOR` or `core.editor` is set). |
| Refusing a compound `python -c`, or a Python program behind a `cd`, when the approval card is built | In ask mode the user sees the card first and the analyzer refuses when the command runs, so one approval can go to a command that is then refused (two real ask-mode runs: 2 and 3 approvals, too few to size). The refusal of a Python program behind a `cd` comes at the same point: it follows the first card and the way out asks again, which `tests/agent/meta_tools/bash/test_python_program_directory_through_shipped_stack.py` pins on the real bash tool under the shipped middleware stack. For the bash tool the permission engine sees only the unconditional block categories, so an ordinary `python -c` keeps reaching the ruleset and the read-only classifier (`agent/security/checks.py::check_shell_threats`); refusing earlier would replace the refusal text with a generic one and change how the engine reads `python -c`. | Users are seen approving refused commands again and again. |
| Keeping background starts on the approval layer's category filter (`agent/security/checks.py::_UNCONDITIONAL_BLOCK_CATEGORIES`) | The filter exists for approval cards and lets `python -c` and `node -e` through; a foreground shell reading them is refused at execution (a lone `python -c` runs in the foreground's wrapper instead), so a background start ran what a foreground shell would not. A background job runs a shell as a foreground command does, so it takes the foreground's verdict: the analyzer's full BLOCK level, then the path and host verdict under the same workspace and grants (`validate_bash_command`). The cost is measured on the local corpus: the text layer alone refuses 1,614 more bash calls, about 9% (an upper bound, since events do not mark background calls). | Field reports of a legitimate background job refused by the text layer, with its command and verdict. |
| Handing a Python program behind a `cd` that leaves the workspace root to the shell | The guards read such a command as Python and stand down for it (hidden characters only) on the strength of the wrapper's audit hook, so a shell run would carry the text past checks that never read it as shell text (`agent/security/SECURITY_SYSTEM.md`); and for `python -c` the shell route ends in the validator's refusal that says to send `python -c` alone, which drops the `cd` the model asked for. Teaching every guard the root would need the engine, the tool and the executor to agree on it, and only the executor's root says where `/workspace` is. Starting the wrapper in the directory is no way either: the Python subprocess takes its sandbox's writable directory from its working directory (`executors/local/_python_subprocess.py`), so a subdirectory would narrow what the program may write. The executor refuses the command (`PYTHON_DIRECTORY_UNSUPPORTED`) and its message itself names the ways out, because the default chain shows the model the message and not the hint. The refusal costs the model more steps, not the task: 28 of 1,093 foreground commands that route to Python (2.6%) in a local bench archive led with a `cd` that leaves the root (the archive is not in the repository), and all four real-model observations (two models, a prompt that said to follow the refusal text) ran the program after one to three more steps, two by saving it to a file and running it after the `cd`, two by `os.chdir` in the program. Four observations are no rate. | Counting the refusals in production (their text starts with "A Python program cannot run after"; the category `PYTHON_DIRECTORY_UNSUPPORTED` does not reach the stream events) shows a material cost, and either every guard gets the workspace root from the one source the executor uses, or the wrapper can run the program in the directory without narrowing the sandbox's writable scope: starting there is no way, but moving there once the sandbox and the audit hook are set up is (a program's own `os.chdir` already does it on the real tool, which `tests/agent/meta_tools/bash/test_python_program_directory.py` pins). |

## Known Limits

| Limit | What is known | Closes when |
|-------|---------------|-------------|
| `python -c` read from words | The refusal reads the words a shell passes on (`toolkits/code_execution/security/inline_python.py`). A `python -c` that sits in a string some other program turns into a command (`ssh host "python3 -c …"`, `watch "…"`, `env -S "…"`, `su -c "…"`, text piped into `sh`) is one word of that program and is not refused; the scripts of `sh -c`, `eval`, `$(…)` and of a heredoc a shell reads are read. The words cannot tell a run from a program that is only given the name `python` and a `-c` of its own (`conda install python -c conda-forge`), so that is read as a run; a variable is read as the interpreter only when it is named like it (`$PYTHON`), so `$PY -c …` is no run to the words. A `$(…)` in the body of a heredoc a command only reads is read as a script whatever the marker, so a shell script written with `cat > run.sh <<'EOF'` that holds `x=$(python3 -c …)` is refused; of 13,101 distinct commands of a local bench archive, 480 carry such a heredoc and none is refused through its body. On the same 13,101 commands the reader and the text rule it replaced differ on 10: each is a run with interpreter options (`python3 -u -c`, `python3 -W error -c`) that the text rule let through and the reader refuses; no command the text rule refused passes now. Measured 2026-12-01. | A refused-command corpus or a production record shows a run started through such a string, or `command_readings` reads those programs' strings as it reads `sh -c`. |
| The PTC import path has no real-model evidence | The route of `python -c` programs was checked with real models (four models, synthetic English data). The server test of the PTC path (`myrm-agent-server/tests/api/agent/test_mcp.py::TestAgentMCP::test_agent_with_12306_python_mcp`) fails on its own premise: the model calls the MCP tool directly instead of importing `skills.mcp_…`. | That premise is fixed and the path is run with a real model. |
| Background PTY on unsandboxed macOS hosts | Two failures. A job can exit 1 with no output: on the product path 5 of about 21,400 spawned jobs (2.3×10⁻⁴), where the reader's first read of the master returned end of file while the child was alive, so the slave was invalid before the child's first write; the trigger was not located and a standard-library probe never reproduced it (0 of 83,931 iterations, about 19 expected). And `openpty()` can hang on the event-loop thread (seen once, over 5 minutes): reproduced without product code and correlated with closing the master before reaping the child, which is the product's order (9 of 50 probe runs against 0 of 30 the other way; one-sided p = 0.011 by run, 0.07 by cell: moderate evidence), never compared on the product path. The published path carries comparison data and a change would have no control, so it is left as it is. Only hosts that run the PTY path without the OS sandbox are affected (test stacks, a developer machine with the sandbox off); containers and production Linux hosts are not. The rates came from artificial concurrency at load 12–112; the everyday rate was not measured. | A failure is found on the product path with a stack, or an everyday rate is measured. |
| Platforms and paths without data | Measured on a macOS arm64 local executor (bash 3.2.57, git 2.56.0, no OS sandbox); Linux has CI unit tests only. No data: the Docker image's `/bin/sh` for background jobs and bash version differences; what a command that reads stdin gets under the sandbox and Docker paths; the sandbox-enabled path's background working directory and script files (checked by hand once, not archived); a full WebUI round of the bash tool. Windows PowerShell and CMD: their wrappers do not isolate stdin, and with no Windows host nobody has observed whether a stdin-reading command blocks until the timeout or breaks the session there. | A Linux or container environment is available (a CI Linux job, a running Docker daemon), or a bash tool failure appears that only occurs on the sandbox or Docker path. |

## Key Dependencies

- `backends`
- `runtime`
- `skills/mcp`
- `toolkits`
- `utils`
