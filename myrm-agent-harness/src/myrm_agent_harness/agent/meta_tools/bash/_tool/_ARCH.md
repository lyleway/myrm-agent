# bash/_tool/

## Overview
bash 工具横切能力域：LLM 描述提示词、输出格式化/截断、退出码语义、多模态、后台监听、被存下的输出流的 UI 告知、失败转 `ToolError`、后台进程工具的 action 处理器。

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | 域包入口，不导出符号；调用方按模块路径导入。 | — |
| `tool_description.py` | Internal | 静态缓存稳定的工具描述 `TOOL_DESCRIPTION_EN` / `TOOL_DESCRIPTION_ZH`，`resolve_bash_code_execute_tool_description` 按 locale 取其一（能力与交互式程序的出路/独立与未知返回的合并与观察规则/专用工具路由/每次调用都当作全新开始的状态/输出与错误约定/后台任务进度标记）；参数限制归 `helpers.py` 的 `BashInput` 字段，后台作业管理归 `bash_process_tool`，落盘输出的读回路径归 eviction 页脚，描述不重复这三处。 | ✅ |
| `formatting.py` | Core | 输出压缩编排、截断、脱敏、wrapping；消费压缩域 `BASH_OUTPUT_MAX_CHARS` 做硬截断，截断后的头部若停在私钥正文里，由 `close_open_key` 收口，脱敏就不会把警告与尾部当作该私钥的剩余部分遮掉。`read_exit_code()` 是 `format_result` 的读回端：只认工具自己追加在输出块末尾的 `[exit_code: N]`（其后至多跟一行 `[Auto-Hint]`），输出里同形的文字不算；没有该行的完成输出为 0，后台未结束、报错文本与非 bash 结果为 None。 | ✅ |
| `exit_semantics.py` | Core | Exit-code 语义解释（grep=1、git diff、信号）。 | ✅ |
| `terminal_hints.py` | Core | 输出模式故障自愈诊断与伪成功（Masked Success）防护。 | ✅ |
| `helpers.py` | Core | BashInput schema（`reason` 必填且拒绝空串与纯符号占位，需含至少一个字母/数字/文字字符，不设固定字符数下限；`command` 不得为空或纯空白，在入口拒绝并说明原因，免得空命令带着 shell 注入头走到执行器、被安全扫描按头里的文字拦下；两处校验只在报错时起作用，不改变交给模型的工具定义）、OS hint、上下文恢复/访问追踪（访问记录按聊天 id 记，不用运行时会话键 `chat_<id>`，与其他写入方一致）。 | ✅ |
| `multimodal.py` | Core | Vision ContentBlock 内联返回（生成图片）。 | ✅ |
| `background_listeners.py` | Core | 后台 spawn ptc_notify 监听与退出分类。 | ✅ |
| `evicted_emit.py` | Core | 把一次 bash 调用里被整份存下的输出流告知 UI（引用、字符数、行数），好让 UI 提供「查看完整输出」：成功路径带给模型看的预览（只对 stdout），失败路径不带预览（步骤的 stdout 留着执行中累积的部分输出）；失败路径上某条告知出错只记警告，不盖住原错误。 | ✅ |
| `failure.py` | Core | `build_failure_error`：一次 bash 调用抛出的异常变成交给模型的 `ToolError`；`BashExecutionError` 另带它的修复提示、错误类别和被存下的输出流，并追加输出模式诊断。 | ✅ |
| `process_handlers.py` | Core | `bash_process_tool` 各 action（list/output/wait/kill/stdin）在会话后台任务上的处理器；`output` 与已结束任务的 `wait` 经 `registry.read_output` 读输出窗口（脱敏在工作线程里做，不占事件循环），带同一组输出字段（两路输出、`dropped`，这次读取没有给出的行数 `omitted_lines`（大于 0 时才出现），其时任务有日志再带 `log_file`，日志的工作区相对路径）；`list` 为每个有日志的任务带 `log_file`；`output` 与仍在运行的任务的 `wait` 带空闲标记及其说明，作业打印过未换行的文字时再带 `partial_line`（未结束的最后一行，通常是提示）；已结束的任务若留下仍在运行的进程，`list` / `output` / `wait` 的结果带 `leftover_processes`（大于 0 时才出现）；`output` 或 `wait` 返回了任务自己的退出结果时，向唤醒处理器报告「已读」（`list`、仍在运行的任务的 `output`、超时的 `wait` 不报告；被终止的任务不会被结算，也不报告），该任务结束所排的唤醒回合据此让位；四个按 pid 的动作（output/wait/kill/stdin）遇到登记表没有的 pid 时共用一个回话，按本会话台账里该 pid 的最新一行如实回答（已结束，带退出码与日志名；已被终止；记为 orphaned 或 running 的只说结果未知），台账没有、只有别会话的行或读不了时仍回「No background process with pid=… in this session.」，回话不算「已读」，并按 `outcome` 记 `bash_bg_lookup_miss`；`kill_report` 如实说明停止的效果（任务进程组内是否发现还有进程在运行；平台无法列出进程组时只说发出了什么信号）。门面 `bash_process_tool` 负责 schema、能力校验与分发。 | ✅ |

## Changing model-visible text

The static description, the `BashInput` field texts and the Returns fallback sentence of an MCP function doc (`agent/skills/mcp/schema_doc_utils.py`) are the contract the model works from. A line that looks redundant may be carrying behaviour, so changing one is an experiment, not an edit: preregister the quantity each deleted block would move, compare paired real-model runs, read every transcript behind a crossed trigger line, and recompute the token budgets (`tests/architecture/test_tool_wire_budget_gate.py`, `test_prompt_token_budget_gate.py`) in the same commit.

**What the shipped text was shown to be.** The rewrite from the earlier description (1,395 EN / 1,931 ZH tokens, o200k_base) to the current one (659 / 726) was accepted by a preregistered paired comparison on the code of 2026-11-27: 176 passes against 174, one-sided 95% lower bound −3.69 pp (cluster bootstrap 5th percentile −3.37 pp). That shows "not worse by more than 5 pp", not "no difference". Trigger lines were crossed five times (four in the block audit, one in that recheck) and every transcript behind them was read. Four were not attributable to a deleted line. The fifth was: two failed calls traced to the deleted "do not wrap code in `python -c`" sentence, without lowering the pass rate, and the sentence was not restored (table below).

**What is not claimed.** No saving: the prefix cache absorbed the smaller first request and the uncached total did not differ significantly. No effect of the rewrite on how often Chinese-language runs use the progress markers: a gain seen in one batch (4 of 10 runs to 10 of 10) did not reproduce on the landed code (0 of 4 to 1 of 4). Nothing beyond the conditions measured: DeepSeek V4.1 Flash and Muse Spark 1.3 contributor, synthetic tasks, a macOS local executor, seven or eight tools in the request. Not measured: the production models; the Docker image, where the two deleted lines (preinstalled libraries, paths under `/workspace/`) were true; a request with the full product tool set; Windows and the WebUI. Rerun the paired comparison on the changed model or tree before claiming any of them.

**Three texts speak about an unknown return shape.** The description and the Returns fallback sentence agree: print the real value as `[OBSERVATION]` and continue in the same block. Item 3 of the MCP read hint (`agent/meta_tools/file_ops/core/mcp_read_next_step_hint.py`) says to print it, end stdout, and compose the final call in the next bash call. A change to one of the three needs a look at the other two.

### Decisions Not Taken

| Not done | Why | Reopen when |
|----------|-----|-------------|
| A slimmer description (625 EN / 688 ZH tokens) | The preregistered gate needs both languages: EN missed (lower bound −16.7 pp against −10 pp), ZH passed. The first-request saving (EN −877, ZH −1,271 tokens) was absorbed by the prefix cache: the uncached total differed by −243 (EN) and +1,140 (ZH) tokens, both intervals spanning zero. | The user asks, or online records show a measurable cost of the description's size (context pressure, first-request latency). |
| The refused syntax listed in the description | Syntax refusals were 7.92% of bench bash calls (`;` 6.16%, since lifted) and 87.2% of them passed on the next call. Runs whose description named the rule refused `;` at 0.93 times the rate of the others (stratified, 95% CI 0.77–1.08): no detectable effect, while the listing costs 9–65 tokens on every request and pays for itself only if `;` refusals fall by 18.7%–32.3%. | A refusal class appears that the model does not recover from on the next call. |
| The deleted "do not wrap code in `python -c`" sentence put back | The failures it was blamed for are the compound form (a `python -c` among other statements), which that sentence does not fix: 7 failed calls under the old text and 7 under the current one. Two calls were attributable to its absence, without lowering the pass rate. The refusal text of a compound `python -c` now gives the instruction on the spot. | The refusal of a compound `python -c` is withdrawn, or bench or online data show its failures growing because the sentence is gone, or the user asks. |
| Item 3 of the MCP read hint rewritten to agree with the description | A rewrite in the description's direction was tested on 104 paired runs: neither the harm line nor the benefit line was crossed (passes 102 → 104, calls 3.18 → 3.16, runs guessing a field 0 → 2, under the line of 3). The preregistered disposition for that result is to record it. The hint is not claimed harmful: every comparison ran with it in place. | Online data show models splitting a call whose result shape is known because of that sentence, or the file changes for another reason. |

## Key Dependencies

- `../_compression/output_compressor`（语义压缩，单向依赖）
- `../_compression/constants`（`BASH_OUTPUT_MAX_CHARS` 阈值消费方，单向依赖）
- `../_background`（后台监听；进程工具处理器读写后台任务注册表）
- `../_executor/error`（共享异常）
