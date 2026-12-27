# bash/_executor/

## Overview
BashExecutor 聚合根与执行编排域：同步/后台执行、上下文构建、技能 staging、会话生命周期。

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | 域聚合出口：导出 `BashExecutor`、`BashExecutionError`。 | — |
| `executor.py` | Core | BashExecutor 聚合根（DI 编排，MRO: Execute → Background → Prepare → Context，由架构测试锁定）；`set_path_policy` 收下这次运行的路径区域，经 `CallerScope` 交给 MCP IPC 服务端，服务端不读调用方的上下文变量；`set_run_config` 同样收下这次运行的 `RunnableConfig`，经 `CallerScope` 与每次调用的 `IPCCallContext` 交给内置处理器，使脚本发出的通知回到这次运行的流里；构造时收下所属 agent 的 `McpSkillSet`（`mcp_skills`），并据此建这个执行器自己的 `SkillExecutor`：脚本能导入什么是 agent 的属性，不是进程的属性。 | ✅ |
| `execute_mixin.py` | Core | 同步 ``execute()`` 编排；stdout/stderr 对称 eviction；失败路径双流落盘 + ``BashExecutionError`` 携带 eviction 引用；一次技能执行起一个只属于它的 MCP IPC 服务端（`AsyncExitStack`，脚本无论怎样结束都随之停止）；失败路径先剥掉 MCP 调用标记（模型不读标记和 nonce），并附上失败前已完成的 MCP 调用摘要。技能的保存设置只交给该技能脚本的纯调用（`plain_skill_call`）：命令按纯调用走 `ensure_skills_in_workspace(pristine=True)` 先把工作区里的技能目录还原成随包文件（还原失败则不交设置），其余命令照常执行但不带设置，失败消息末尾附 `settings_withheld_note`。会话有工作区根目录时才执行 Office 写入审计（`OfficeBashAudit`）。返回的 `generated_files` 是这次运行留在工作区里的文件，加上 MCP 工具返回给脚本的图片（`CallerScope.result_images.saved`，存在 `.context/{chat}/mcp_images`，不进产物列表，视觉模型照常看到）。 | ✅ |
| `background_mixin.py` | Core | ``spawn_background()`` 后台进程注册（后台作业默认受当前 agent 能力句柄约束）；作业与前台命令在同一目录起跑（`_execution_workspace_root` 给出的根：项目绑定的聊天里是项目目录而不是会话自己的存储目录），启动作业不改动执行器的绑定；命令里的 `/workspace` 与前台命令一样换成这个根再交给 shell（根带空格或 shell 元字符时，在 shell 当普通文本读的位置加引号，文件夹名不会被拆开或当命令执行；威胁检查、作业列表与命令执行记录里仍是模型写的原命令）；由平台自己的 bash 读命令（与前台会话同一方言，`source`、`[[ ]]` 照常可用，命令前带与前台同一份注入头 `scripts/resilience_init.sh`；没有 bash 的 Windows 用 PATH 上的 ``sh``，它读不了 bash 文本的头，作业只读命令本身）；作业进程的环境是宿主放行环境加调用方 `env`，没有按命令凭证（`build_command_env` 只在前台命令路径上调用）；剥离裸尾 ``&`` 防孤儿进程；启动前对模型写的原命令做两道判定，与前台同源：文本层 BLOCK（``analyze_command``，不经审批层的类别过滤），再是路径与域名（``validate_bash_command``，同一工作区与附加路径、同一域名白名单）；任一不过即不派生（后台和自动让出都走这里启动 shell，权限引擎只把 Python 源码当 Python 看）。 | ✅ |
| `prepare_mixin.py` | Core | 代码类型检测（整条命令恰好是一段 Python 程序才交给 Python 包装脚本，改写提示与语法错误提示取决于检测到的包装形态 `CodeDetectionResult.wrapper`，而不是命令文本里有没有 `python`、`-c` 字样）、`CallerScope`（服务端替哪次运行调用，由宿主决定；含这次运行的路径区域，没有区域到达工具时用默认禁区并记 WARNING，这次 bash 调用的 id，真人是否批准过这段脚本 `script_approved`，这个执行器所属 agent 的 `mcp_skills`（服务端只在这一组技能里解析名字），以及这次执行自己的 `ResultImageStore`（`result_images`：工具返回给脚本的图片存成文件，脚本拿到路径，`images_dir(session_id)` 定存放目录）与这次运行的 `RunnableConfig`（`run_config`：`set_run_config` 收下、随作用域交给服务端，脚本的 `tools.notify` 事件据此回到这次运行的流，不按 session 查表）；内联脚本读入后，把它的代码命名的工具集合放进 `CallerScope.script_tools`（`_script_tools`，与审批阶段同一个读法，星号导入按执行器自己的 `McpSkillSet.exports` 展开、名字在同一组技能里解析，读不全则为空，服务端不按集合限制；每个运行的内联脚本在这里记一次读得懂或读不懂，`record_script_read`，复核点见 `agent/security/SECURITY_SYSTEM.md` 第 18 条）、技能命令按需起这次执行的 MCP IPC 服务端（`PreparedExecution` 带回该服务端的标记 nonce）；内联 Python 之外，裸 `[cd <工作区根> &&] python[3] <file>.py` 形态的保存脚本若导入宿主能服务的 MCP 技能，也由宿主读入并走同一套技能运行时，但其服务端范围带 `script_file`，拒绝一切 MCP 工具（宿主只批准了命令，从未审过文件里的代码）；其余启动形态（带参数/管道/环境变量前缀等）仍交给 shell；整条命令是一段 Python 程序、但前置的 `cd` 离开工作区根时，运行前以 `PYTHON_DIRECTORY_UNSUPPORTED` 拒绝（包装脚本从根起跑、不执行 `cd`；不交给 shell，因为引擎对 Python 文本的放宽以包装脚本为前提），拒绝消息本身写明出路（默认链只把消息给模型、不给提示）；技能 staging；MCP 技能的超时下限取该技能各 server 最长 `execute_timeout` + `MCP_HOST_MARGIN_SECONDS`（不低于 `MCP_MIN_TIMEOUT`），使带名字的错误先于宿主的终止到达脚本。语法预检只校验模型自己的程序（技能代码取 `SkillExecutionContext.user_code`，即客户端之后、包装脚本单独编译的部分），报错的行号以它的第一行为 1，并带出错行的原文。 | ✅ |
| `context_mixin.py` | Core | ExecutionContext 构建（带当前请求的取消令牌，使停止能到达在跑的命令；技能命令带 `enter_work_dir`，从技能目录起跑）、`_execution_workspace_root`（`/workspace` 对 shell 与解释器的含义：执行器绑定的根，未绑定才用会话自己的工作区目录；保存脚本的解析与执行上下文共用它）、OAuth issuer 作用域、事件日志。 | ✅ |
| `constants.py` | Internal | 共享常量（MCP 超时下限、宿主相对 server 调用上限的余量）。 | — |
| `workspace_manager.py` | Core | 工作区薄委托（懒加载绑定存储根）。 | ✅ |
| `skill_workspace_manager.py` | Core | 技能文件 staging 路径解析；`pristine=True` 时先移除工作区里该技能的旧副本（技能目录是符号链接时只解除链接；`.claude` 或 `.claude/skills` 是符号链接则拒绝）再按存储里的原文件重新 staging。 | ✅ |
| `mcp_citation_handler.py` | Core | MCP Metadata Extractor：只信任带这次执行的 IPC 服务端 nonce 的标记（调用方显式传入；没有 nonce 即不信任任何标记）；从标记解出的内容以及自己不认证的形似标记片段会再脱敏（输出脱敏器放行了它们）；`extract_completed_calls` 供失败路径取出去标记的 stdout 和「失败前已完成的 MCP 调用」一行摘要。 | ✅ |
| `event_logging.py` | Internal | 命令执行事件日志（命令经 `redact_command_line` 脱敏，输出经共享脱敏器，再分类）。 | ✅ |
| `error.py` | Core | 结构化 ``BashExecutionError``，携带 stdout/stderr eviction 引用与异常消息脱敏。 | ✅ |
| `auto_yield.py` | Core | 前台白名单命令超时自动后台化；返回只带作业最后 50 行（经 `registry.read_output` 读取，脱敏在工作线程里做，不占事件循环；`build_auto_yield_return` 是协程），作业打印得更多时输出行之前有一行说明漏了几行，作业有日志时一并给出日志路径；转后台的返回在输出行之后带作业未结束的最后一行（提示没有换行，输出行里读不到它）。 | ✅ |
| `command_classifier.py` | Core | 命令分类器（READ/WRITE/DANGEROUS/NETWORK/GIT/SEARCH/PYTHON/SKILL）。 | ✅ |

## Key Dependencies

- `../_compression/output_eviction`（大输出落盘）
- `../_background`（后台任务注册表）
- `toolkits.code_execution`（执行器）
