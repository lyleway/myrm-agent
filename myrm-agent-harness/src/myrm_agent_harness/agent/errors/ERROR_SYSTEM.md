# 工具错误处理系统（Error Handling System）

---

## 设计目标

为 Agent 工具执行链路提供统一的错误捕获、格式化和前端展示机制。
确保 LLM 能收到结构化的诊断信息和恢复建议，前端用户能看到清晰的错误提示。

---

## 硬错误 vs 软错误

工具错误分为两种模式，选择哪种取决于错误的严重程度：

| 模式 | 机制 | 前端表现 | 适用场景 |
|------|------|----------|----------|
| **硬错误** | `raise ToolError/BrowserError/WebSearchError` | 红色错误提示 + `status="error"` | 操作失败、不可恢复 |
| **软错误** | 自行 catch 返回错误字符串 | 无红色提示，LLM 自行判断 | 可降级、不影响主流程 |

**硬错误**经过中间件统一处理（`format_tool_error` → `format_for_llm()` 协议），LLM 收到结构化诊断信息。

**软错误**由工具自行处理，返回 `"Error: ..."` 或 `"Failed to ..."` 字符串。这些错误不触发前端红色提示，LLM 自行决定是否重试。这是有意为之的设计——memory、cron、skill 等辅助工具的失败不应中断主流程。

---

## 端到端数据流

```
工具抛出异常（ToolError / BrowserError / WebSearchError / Exception）
    ↓  默认配置（EngineParams.enable_replan 为真）下 ReplanMiddleware 先接住（位于拦截器之内）：模型读到 str(e)，不经 format_for_llm()；终端错误只登记类型化的配置、鉴权、启动失败（`register_config_or_auth_error`）；见 ../middlewares/MIDDLEWARE_SYSTEM.md
tool_interceptor_middleware  ← 外层，执行器 execute_with_retry 在这里；除 Timeout 外的各步只在异常到得了执行器时运行（未挂 Replan，如评测执行器）
    │ Timeout 保护（asyncio.timeout）：bash/browser 120s, file 30s, 默认 60s；有无 Replan 都生效
    │ 智能重试（max_retries=1）：仅对瞬态错误，bash 不重试（不幂等）；错误历史记录：每次尝试的 attempt/error/elapsed_ms
    │ format_tool_error(): 调用 format_for_llm() 协议；ToolError 分支：ToolMessage 带 error_category 与 error_hint（即 user_hint）；终端错误登记（`register_terminal_error`，执行器的异常分支与 handle_execution_error 调用）：ToolError 声明的 network_blocked / sandbox_ro，以及类型化的配置、鉴权、启动失败
    │ 构建 ToolMessage(status="error", content=格式化后的错误文本)
    ↓
event_handlers._handle_tool_result()  ← 事件转换层
    │ 检测 status=="error"，交给 tool_error_events.tool_error_events()（用户可见文本的剪裁与限额事件见 ../streaming/STREAMING_SYSTEM.md）
    │ 发送 TASKS_STEPS 事件（step_key="{tool_name}_tool_error", status="error", tool_call_id=msg.tool_call_id）
    │ fault_side 归因：ToolMessage.error_category（ToolErrorCategory）→ classify_tool_fault_side()
    │   - guard/guardrail 类（pii_guard/estop/loop_guard/guardrail_blocked 等）→ owner（用户内容/配置触发）
    │   - 审批拒绝类：policy_denied（策略拒绝）→ owner；user_declined（用户拒绝）、approval_timeout（审批超时没人回答）→ unknown（不归咎任何一方，前端不显示归因标签）
    │   - 配置/鉴权类：config_or_auth（搜索服务商拒绝了密钥，或缺密钥、缺端点；搜索工具抛的是搜索异常而非 ToolError，由 ReplanMiddleware 为这类失败附带该类别）→ owner（只有搜索配置的主人能修好，前端显示「密钥或配置有误」徽标）
    │   - 调用次数上限类：tool_call_limit（LangChain 的工具调用上限拒绝了这次调用，该结果不带 error_category，由 tool_error_events 按其开头的固定句式给出该类别）→ unknown（本轮自己的预算花完了，没有工具坏掉，前端按警告色显示、不带归因标签）
    │   - 执行类（timeout/oom/syntax/not_found 等）→ harness_tool（内置工具自身失败）；无 error_category 时默认 harness_tool
    │ tool_call_id 与成功路径一致：trace_builder 借此将 error 步骤与 tool_failure 生命周期事件合并为同一条记录，避免 trace 双写
    ↓
SSE 推送到前端
    ↓
messageStreamHandler.ts  ← 前端消费
    │ 构建 ProgressItem（error=error_content）
    ↓
ProgressSteps.tsx  ← UI 渲染
    └ 红色错误区域显示（含重试历史）
```

另有 `AgentEventType.ERROR` 顶级通道用于非工具层面的系统错误（如流中断）。

---

## `format_for_llm()` 协议

执行器通过 duck typing 调用异常的 `format_for_llm()` 方法。任何异常只要实现该方法，其结构化诊断信息就会自动传递给 LLM。默认配置下 Replan 先接住异常，模型读到的是 `str(e)`，该协议只在执行器接到异常时（未挂 Replan）调用。搜索失败里属于账户自身状态的一类（额度或余额用尽、服务未开通、Key 与套餐不匹配）无论服务商写了什么，两条路径的模型文字都是同一句固定话（`ACCOUNT_STATE_SENTENCE`，不含服务商名与状态数字，也避开循环守卫读作沙箱越界的措辞），执行器路径的 Hint 行同样按类别（不重试、不改写查询）。只有默认配置会把失败文字交给循环守卫的错误签名检测：服务商写的「access denied」「forbidden」若进了文字，同一签名第 3 次失败就以 `sandbox_boundary` 中断运行；未挂 Replan 时执行器自己回答，守卫不读这段文字。失败日志里仍写服务商给的状态与错误码，模型文字里不写。

```python
# _tool_helpers.format_tool_error() 的核心逻辑（由 tool_executor 的 execute_with_retry 与拦截器的 handle_execution_error 调用）：
format_fn = getattr(e, "format_for_llm", None)
if callable(format_fn):
    return format_fn()  # 优先使用结构化格式
content = f"{tool_name} execution failed: {e}"  # fallback
```

### 实现了 `format_for_llm()` 的异常

| 异常类 | 输出内容 |
|--------|---------|
| `ToolError` | Error + Error Code + Hint + Diagnostic Info + Recovery Suggestions |
| `BrowserError` | Error + Error Code + Context + Diagnostic Info + Recovery Suggestions |
| `WebSearchError` | Error + Hint |
| `SearchAPIError` | Error + Error Code + HTTP Status + 可重试/不可重试或账户状态固定提示 + query |
| `SearchConfigError` | Error + config_key + configuration hint |
| `AllQueriesFailedError` | Error + Error Code + retryable hint (from the context that decided the search) + failed queries list |

---

## 异常体系

### 1. ToolError（通用工具异常）

- **位置**：`utils/errors.py`
- **使用者**：tools（file_read, file_write, file_edit, bash, glob, grep）、web_fetch_tool
- **属性**：

| 属性 | 类型 | 用途 |
|------|------|------|
| `message` | str | 技术错误消息 |
| `user_hint` | str | 给 LLM 的修复提示：经 `format_for_llm()` 进模型文本，执行器分支另把它放进 `error_hint`；Replan 不带它 |
| `diagnostic_info` | dict | 诊断上下文（可选，复杂场景使用） |
| `recovery_suggestions` | list[str] | 恢复建议列表（可选，复杂场景使用） |
| `error_code` | str | 错误分类码（可选，用于统计） |
| `error_category` | property → `diagnostic_info["error_category"]` | SSE / ProgressSteps Badge（如 `guardrail_blocked` →「安全拦截」）；执行器分支带上全部类别，Replan 只带归因不是 harness_tool 的枚举内类别 |

`bash_code_execute_tool` preflight 抛出的 `ToolError` 会原样重抛（保留 `diagnostic_info`），经 `ReplanMiddleware`（默认）或 `tool_executor`（未挂 Replan）→ `ToolMessage.additional_kwargs` → SSE `error_category` 到达前端。

### 2. BrowserError（浏览器异常树）

- **位置**：`toolkits/browser/exceptions.py`
- **继承**：`Exception`（独立异常树，通过 `format_for_llm()` 协议与中间件对接）
- **子类层次**：

```
BrowserError
├── BrowserPoolError（BrowserLaunchError（EngineUnavailableError）, BrowserPoolClosedError）
├── BrowserSessionError（BrowserNavigationError）
├── BrowserToolError（ClickTargetUnreachableError, RefBlockedError, RefNotFoundError）
└── AriaError（AriaAcquisitionError）
```

- **特点**：`BrowserNavigationError`、`RefNotFoundError` 拥有智能诊断建议生成（根据 URL 变化类型、错误原因等动态生成）；`RefBlockedError` 在元素被打开的浮层遮住时先于页面操作抛出，提示先处理浮层

### 3. WebSearchError（搜索异常树）

- **位置**：`toolkits/web_search/core/exceptions.py`
- **继承**：`Exception`（独立异常树，通过 `format_for_llm()` 协议与中间件对接）
- **子类层次**：

```
WebSearchError
├── SearchAPIError（含 ErrorContext: query, status_code, error_code, response_body, retryable, metadata, kind, declared_final）
├── SearchConfigError（含 config_key；缺密钥，或服务商明说不认这把密钥）
└── AllQueriesFailedError（含 failed_queries 列表 + primary_context）
```

- **特点**：每次失败的类别（`SearchFailureKind`：配置或凭证、账户状态、限流、瞬时）只在 `failure_kind` 里读一次，由 `ErrorContext.kind` 记录；适配器认得的错误直接声明类别（火山引擎按 `CodeN` 码表；Keenable 的 401 与 403 `credentials_forbidden`/无 code 为配置或凭证、其它带 code 的 403 为最终失败、402 为账户状态、429 为限流，其后错误体的布尔 `retryable` 决定瞬时或最终，没有该标记时 408/500/502/503/504/529 为瞬时、其余为最终失败），适配器声明为最终失败时写入 `ErrorContext.declared_final`，其状态与措辞不再被 `failure_kind` 或 `is_config_or_auth_context` 改写（Keenable 的目标侧封禁 403 因此不改读成密钥被拒）；其余按状态与结构先判、再按措辞判，无状态的额度措辞只读作限流；重试、链上冷却与熔断都只是对这个类别的一行判断。`SearchAPIError` 通过 `ErrorContext.retryable`（类别为瞬时）告知 LLM 是否可重试，`AllQueriesFailedError` 列出所有失败查询的详情，其 `primary_context` 是决定这次搜索结局的那次失败：凭证被拒（服务商回哪个状态拒钥都算，401、403 之外的由适配器认出）或配置缺失时就是它（链上每一跳都被拒才算定论），熔断器据此识别无法靠重试修好的搜索失败

### 4. Sandbox ExecutionHelper

- **位置**：`toolkits/code_execution/executors/common/error_handler.py`
- **机制**：装饰器模式，构建 `ExecutionResult` 而非抛异常
- **与上述体系独立**，通过 `ExecutionHelper.build_error_result()` 返回结构化结果

### 5. ExecutionResult 动态错误提示

- **位置**：`toolkits/code_execution/executors/models.py`
- **机制**：`ExecutionResult.__post_init__` 自动调用 `generate_error_hint()`，基于 `error_category` + `stderr` 正则提取生成精准修复建议
- **分类依据**：`classify_execution_error` 先看退出码，再只读输出里顶格的行，回溯里缩进的栈帧和源码行不参与（`urlopen(url, timeout=3)` 这样的源码行不会被当成超时）。`ExecutionResult.network_open` 为真（沙箱放行了网络）时不判 `network_blocked`：这时被拒的连接、失败的解析只是命令自己的失败。Python 路径取本次运行的网络策略；bash 路径取常驻 shell 启动时的策略，策略没有任何沙箱执行时同样视为放行
- **数据流**：`ExecutionResult.error_hint` → `BashExecutionError.error_hint` → `ToolError.user_hint` → `format_for_llm()`
- **覆盖范围**：
  - `import`：提取模块名 → `_IMPORT_TO_PYPI` 映射 PyPI 包名 → `shutil.which("uv")` 命中时优先使用 uv（`uv pip install` vs `pip install`）
  - `not_found`：提取命令名 → 通用提示（`Command '<name>' not found. Install it or check the PATH.`）；不内置按平台的安装命令表
  - `permission_denied`：提取文件路径 → `chmod +x` 建议
  - `sandbox_ro`：只读挂载（含受保护的 `.git/config`、`.git/hooks`）→ 要求把输出写进 `/workspace`；`network_blocked`：沙箱不放行网络（审计钩子的 `Network access is blocked by sandbox policy` 即此类）→ 不要换 HTTP 库重试，改换思路
  - `timeout`：方向性建议（减少数据量/拆分任务）
  - `oom`：方向性建议（分批处理/减少内存）
- **不覆盖**：syntax / unknown（Agent 直接读 stderr 更有效）

---

## 工具接入状态

| 工具 | 错误模式 | 异常类型 | format_for_llm |
|------|----------|----------|----------------|
| file_read_tool | 硬错误 | ToolError | ✅ |
| file_write_tool | 硬错误 | ToolError | ✅ |
| file_edit_tool | 硬错误 | ToolError | ✅ |
| `bash_code_execute_tool` | 硬错误 | ToolError | ✅（含动态 error_hint） |
| grep_tool | 硬错误 | ToolError | ✅ |
| glob_tool | 硬错误 | ToolError | ✅ |
| web_fetch_tool | 硬错误 | ToolError | ✅ |
| browser tools | 硬错误 | BrowserError | ✅（含智能诊断） |
| web_search_tool | 硬错误 | WebSearchError | ✅（含 retryable） |
| memory tools | 软错误 | 自行 catch | — |
| cron tools | 软错误 | 自行 catch | — |
| skill_select_tool | 软错误 | 自行 catch | — |
| skill_manage_tool | 软错误 | 自行 catch | — |
| acp_delegate_tool | 软错误 | 自行 catch + 重试 | — |
| delegate_task_tool | 软错误 | 自行 catch | — |
| todo_write | 无异常场景 | — | — |
| skill_search_tool | 无异常场景 | — | — |

---

## 中间件拦截逻辑

**文件**：`agent/middlewares/tooling/_tool_helpers/helpers.py`（`format_tool_error`，由 `tool_executor.py` 的 `execute_with_retry` 与拦截器 `_tool_execution_lifecycle.py` 的 `handle_execution_error` 捕获异常后调用）

`format_tool_error()` 函数处理三种情况（按优先级），输出统一经 `redact_sensitive_text` + `sanitize` 脱敏；异常文本与 `user_hint` 在拼接前各自经 `redact_closed_text` 收口，停在私钥里的文本不会让整段脱敏把后面的内容一并遮掉：

1. **异常实现了 `format_for_llm()`** → 调用获取结构化输出（ToolError、BrowserError、WebSearchError 等）
2. **异常有 `user_hint` 属性** → 拼接到错误消息后（兼容 fallback）
3. **普通异常** → `"{tool_name} execution failed: {str(e)}"`

---

## 超时和重试机制

**文件**：`agent/middlewares/tooling/tool_interceptor_middleware.py`

### 超时保护（Timeout Protection）

**零配置模式匹配**：
- **慢速工具**（bash/browser/mcp）：120s
- **快速工具**（file 操作）：30s
- **默认工具**：60s

**实现**：`asyncio.timeout()` 自动拦截长时间执行

**超时后行为**：
- 第 1 次：自动重试（指数退避）
- 第 2 次：抛出 `ToolError`，包含完整错误历史

### 智能重试（Smart Retry）

**重试策略**：max_retries=1（总共 2 次尝试）。异常到得了执行器才重试：默认配置下 Replan 先接住工具抛出的异常，不重试；超时由执行器的 `asyncio.timeout` 触发，照常重试

**不可重试错误（黑名单）**：
- `ToolError`（工具逻辑错误）
- `BrowserError`（浏览器逻辑错误）
- `WebSearchError`（搜索逻辑错误）
- `asyncio.CancelledError`（用户取消）
- `GraphInterrupt`（LangGraph 控制流）
- **bash_code_execute_tool**（不幂等，特殊判断）

**可重试错误**：
- 网络错误（`aiohttp.ClientError`、`asyncio.TimeoutError`）
- 并发限流（429）
- 资源不可用（503）

**退避算法**：
- 指数退避 + Jitter：`backoff = 2**attempt + random.uniform(0, 1)`
- 最大退避：10s
- 防雪崩、防雷鸣

### 错误历史记录

**数据结构**：
```python
error_history = [
    {"attempt": 1, "error": "TimeoutError after 120s", "elapsed_ms": 120000},
    {"attempt": 2, "error": "ConnectionError...", "elapsed_ms": 122500},
]
```

**用途**：
- LLM 可看到全部失败原因
- 调试时追踪完整错误链路
- 自动包含在 `ToolError.diagnostic_info` 中

### 真实收益

- MCP 工具卡死 → 120s 自动超时，调用不会无限期挂起
- 网络抖动 429 → 自动重试，瞬时错误无需用户介入（未挂 Replan 时；默认配置下由模型按 Replan 的纠错指引决定是否再调）
- bash 不幂等 → 不重试，不会重复执行副作用

---

## 前端展示

### 事件格式（后端 → 前端）

```json
{
  "type": "tasks_steps",
  "step_key": "{tool_name}_tool_error",
  "tool_name": "browser_navigate_tool",
  "status": "error",
  "error": "Error: Navigation failed\nError Code: BROWSER_NAV_404\n...",
  "messageId": "xxx"
}
```

### UI 组件

- `ProgressSteps.tsx`：检测 `step.error` 字段，渲染红色错误区域
- `getStepTitle()`：通过 `step_key` 匹配 i18n 翻译，fallback 到格式化 tool_name

### 错误样式

- 步骤指示器：`border-destructive shadow-destructive/20`
- 错误文本：`text-destructive break-all` 红色展示
- 错误区域：`bg-destructive/5 border-destructive/20` 背景

---

## 接入指南

### 新增工具异常接入

1. **推荐方式**：使用 `ToolError` 并传入结构化字段

```python
from myrm_agent_harness.utils.errors import ToolError

raise ToolError(
    message="File not found: /path/to/file",
    user_hint="Check if the file path is correct and accessible.",
    diagnostic_info={"path": "/path/to/file", "cwd": "/workspace"},
    recovery_suggestions=[
        "Verify the file path exists",
        "Check file permissions",
    ],
    error_code="FILE_NOT_FOUND",
)
```

2. **自定义异常树**：实现 `format_for_llm()` 协议

```python
class MyToolkitError(Exception):
    def __init__(self, message: str, context: dict):
        super().__init__(message)
        self.context = context

    def format_for_llm(self) -> str:
        parts = [f"Error: {self.args[0]}"]
        if self.context:
            parts.append("\nContext:")
            for k, v in self.context.items():
                parts.append(f"  - {k}: {v}")
        return "\n".join(parts)
```

3. **简单场景**：直接 `raise ToolError(message, user_hint)` 即可

### 错误信息编写规范

| 字段 | 受众 | 语言 | 要求 |
|------|------|------|------|
| `message` | LLM + 日志 | English | 技术准确、简洁、包含关键参数 |
| `user_hint` | LLM | English | 指导 LLM 如何修复或重试 |
| `diagnostic_info` | LLM | English | key-value 结构化上下文（可选） |
| `recovery_suggestions` | LLM | English | 按成功概率排序的恢复建议（可选） |
| `error_code` | 监控系统 | UPPER_SNAKE | 用于分类统计（如 `BROWSER_NAV_404`）（可选） |

### 不需要接入的场景

- **Sandbox 执行错误**：通过 `ExecutionResult` 构建，其 `error_hint` 会传递到 `BashExecutionError` → `ToolError`
- **LLM 模型错误**：通过 `error_types.py` 的三层分类体系处理，用于 model failover，见下方"LLM错误本地化系统"章节
- **系统级错误**（OOM、网络断开）：通过 `AgentEventType.ERROR` 顶级通道
- **软错误工具**（memory、cron、skill 等）：自行 catch 返回字符串，不触发前端红色提示

---

## LLM错误本地化系统

专门为LLM模型执行错误提供多语言本地化支持的独立系统。

### 设计目标

1. **用户友好**：为最终用户提供清晰的多语言错误消息和操作指导
2. **框架独立**：i18n子模块零业务耦合，开箱即用
3. **可扩展**：Protocol抽象支持业务层注入自定义i18n实现

### 端到端流程

```
LLM执行异常（RateLimitError / AuthenticationError / TimeoutError / etc.）
    ↓
stream_fatal_error.py `_emit_fatal_error`（异常捕获，executor 内层）
agent/_internals/agent_runtime.py run_agent_loop 外层 except（executor 外层兜底）
    │ classify_error(exc) → ErrorKind（toolkits/llms/errors/classifier.py）
    │ LLMErrorDiagnostic.diagnose(exc, ErrorContext) → DiagnosticResult（本地化 user_message + resolution_steps）
    │ 构建 error_event（两条路径字段结构一致）:
    │   - error_kind: str（如 "rate_limit"）
    │   - error_type: str
    │   - failover_reason: str
    │   - fault_side: str（确定性责任方归因：model | harness_tool | harness_pipeline | env | grader | owner | unknown，由 errors/fault_side.py 纯规则分类，无 LLM 调用）
    │     error_kind 优先；error_kind 为 UNKNOWN 时以 diagnostic.error_type 兜底（如 api_key → env）
    │   - diagnostic_result: { error_type, user_message, resolution_steps, locale }（本地化诊断结果）
    │   - recovery_actions: list[{id, label, url}]（本地化恢复按钮，由 `diagnostics/recovery_actions.py` 生成，可选）
    │   - cooldown_remaining_ms: int（供应商给出的剩余等待毫秒数，可选；诊断引擎把它写进 user_message，网页前端不读取该字段）
    ↓
SSE推送到前端（compactor.put）
    │ event_logger.log("error", ...)（同字段去 type/messageId 后持久化，供 trace 重建）
    ↓
agentControlEvents.ts（前端消费）
    │ 优先消费 diagnostic_result（user_message + resolution_steps）
    │ 缺失时 fallback getUserFriendlyError(error_kind, rawError)
    ↓
ProgressSteps.tsx（UI展示）
    └ 显示本地化错误消息 + fault_side badge + hint提示 + 恢复动作

event_log 持久化的 error 事件由 trace_builder 重建为 ExecutionTrace.errors（含 fault_side / error_kind / recovery_actions / diagnostic_result），确保会话分析时间线的 outcome 与首不可恢复点对 LLM 致命错误也准确。
```

### 核心组件

#### 1. 框架层（agent/errors/diagnostics/）

| 模块 | 职责 |
|------|------|
| `engine.py` | `LLMErrorDiagnostic` 静态分类器：LLM 异常 → 本地化 `DiagnosticResult`；先试传输类，再试分类器比文本更可靠的三类失败（WAF 质询、订阅档位门槛、供应商策略拦截：传输层异常文本总带 HTTP 状态数字，关键词族会把它们误读成计费、限流或密钥问题），然后是账户类，再进入模型、限流、响应格式、上下文、超时，随后经 `classify_error` 桥接分类器认得而关键词族没认出的失败（`api_key` / `billing` / `rate_limit` / `timeout` / `context_overflow` / `response_format_error` / `overloaded` / `safety_block` / `format_error` / `challenge_blocked`；`model_not_found` 与订阅档位门槛不在其中：分类器把供应商策略拦截归在前者、把档位门槛归在 `context_overflow` 之下，二者用供应商自己的话展示更准），最后兜底 `unknown` |
| `catalog_result.py` | `build_catalog_result`：错误类型 → 本地化 `DiagnosticResult` 的唯一装配点（文案、步骤、供应商给出的等待时长；`entry` 选同一错误类型的另一版措辞，结果的类型不变）；守卫测试 `test_diagnostic_result_single_source.py` 保证全库只有这里构造 `DiagnosticResult` |
| `transport_diagnosis.py` | TLS（`tls_certificate`：证书被拒（链不受信、主机名不符、过期），步骤先核对端点证书、再给企业网络兼容开关并说明改后需重启应用；`tls_transient`：握手被中断，末步与证书卡相同）与连接（`connection`、`custom_endpoint_unreachable`）诊断（连接失败还会沿异常链读取：客户端库把被拒的证书包装成一句「Connection error.」，原因留在底层异常里，底层异常带硬证书信号就判为 `tls_certificate`，自定义端点同样；判定函数是 `toolkits/llms/errors/tls_rejection.py::rejects_certificate`，失败分类器用的是同一个，所以错误卡与重试、换 Key、故障转移说的是同一个原因；短暂信号不沿链读取，因为它包含「wrong version number」「broken pipe」这类也会出现在纯 HTTP 服务或被断开套接字上的措辞；外层不是连接失败的异常保持自己的诊断）；自定义端点的服务名、端口推断 |
| `account_diagnosis.py` | 余额（`billing`）、供应商策略（`opencode_training_policy`）与密钥（`api_key`）诊断 |
| `types.py` | `DiagnosticResult` / `ErrorContext` 数据结构 |
| `i18n/manager.py` | `LocaleManager`：locale 检测 + 捆绑 JSON 加载 + 消息格式化；`locale_chain()` 定义文案的回退链：请求的语言 → 其规范形式 → 同语言的其他目录（`en-GB` 读 `en`；`zh-HK` 读 `zh-TW`（仅宿主注册了繁体目录时存在），再读 `zh-CN`）→ `en`；文案、等待提示与恢复按钮标签共用这条链 |
| `i18n/__init__.py` | `get_locale_manager()` 全局单例 |
| `i18n/constants.py` | `REQUIRED_ERROR_TYPES` 翻译完整性校验 |
| `i18n/locales/` | 中英文 JSON（en/zh-CN） |

#### 2. ErrorKind分类（`toolkits/llms/errors/classifier.py`，13种）

| ErrorKind | 含义 |
|-----------|------|
| `rate_limit` | API请求频率受限 |
| `overloaded` | AI服务过载 |
| `timeout` | 服务超时 |
| `billing` | 余额/额度不足（含订阅额度用尽、无订阅的 403/429） |
| `auth` | 认证失败 |
| `model_not_found` | 模型不存在 |
| `format_error` | 请求格式错误 |
| `response_format_error` | 响应格式错误 |
| `context_overflow` | 上下文过长 |
| `safety_block` | 安全拦截（供应商内容策略或内容过滤器拒绝，含错误码 `content_filter`、`ResponsibleAIPolicyViolation`、`data_inspection_failed`，DashScope 的 “may contain inappropriate content”，Codex 的网络安全标记，MiniMax 的 `new_sensitive`（1027）与 “Content Exists Risk”） |
| `challenge_blocked` | 出口被 WAF/反爬质询拦截（请求未到达模型） |
| `tls_certificate` | 服务端证书被拒（链不受信、主机名不符、过期；请求未到达模型）：不是凭据问题，不换 Key、不冷却 Key、不做回合内重试，可故障转移到备用模型 |
| `unknown` | 未知错误 |

恢复按钮（`recovery_actions`）只给有单击修复的诊断类型，目录见 `diagnostics/recovery_actions.py`：`api_key` → `update_key`，`billing` → `top_up`，`model` / `custom_model_not_found` → `change_model`，`update_key` 与 `change_model` 落到「设置 > 模型服务」（`/settings/models`），`top_up` 落到 `/settings`；其余类型不下发按钮。

供应商原文的展示约定：`unknown` 与 `format_error`（供应商拒绝了请求）的 `user_message` 带供应商自己的话，用户看到的是原因而不是库内部的样子。原话的来源：先读异常自带的应答（`toolkits/llms/errors/error_payload.py::provider_error_message`，沿 `__cause__` / `__context__` 链，依次取传输层异常（`LLMHTTPError`，或客户端 SDK 异常）解析好的 `body`、响应 JSON、非 JSON 的网关页或纯文本；聚合网关把上游错误放在 `error.metadata.raw` 时先取上游那句，包装层的 “Provider returned error” 只在上游缺失时才显示；JSON 转义由 JSON 解码器还原，中文与 emoji 不会变成乱码），应答里什么都没有时才退回异常文本，去掉网关或客户端库放在供应商话前面的前缀（模型传输层自己的 `<供应商> API error NNN:`、`<供应商> stream error:` 与 `<供应商> answer error:`、LiteLLM 代理转发的 `litellm.XxxError:`、`XxxException -`、`Error code: NNN -`，以及新版 OpenAI SDK 不再带应答正文时只剩的 `Error code: NNN`），正文是 JSON 或 Python dict 时只取 `message` 字段（应答体是 `{"errors": [{"message": …}]}` 这种对象列表时取第一条有句子的）；没有句子的 JSON 对象或数组（`{}`、`{'code': 1027, 'msg': …}`、校验记录列表）是数据而不是话，不展示：`format_error` 退到模型词条或通用词条，`unknown` 退回异常类名（以 `[Errno 28]`、`[ERROR]`、`[400]`、`[2024-10-30 12:00:00]` 这类方括号标签开头的文字是话，照常展示；数组只有立即闭合，或首个元素是对象、数组、字符串时才算数据）。随后统一整理（`provider_words._present`）：HTML 错误页只留可见文字（去掉标签、`script`、`style`）；**先脱敏再截断**，供应商回显的密钥不会被截断线切成漏网的前半截；折叠空白，超过 200 字符时截断并以 `…` 标明；整段为空时 `unknown` 退回异常类名。

关键词族读什么文字（`diagnostics/provider_words.py::keyword_text`）：传输层失败（`LLMCallError`）里供应商说了话（上面的 `provider_error_message` 取到的那句，或非 JSON 的网关页文字）时，只读这句话的小写形式（至多 2000 字符），不读传输层自己的前缀 `openai API error 429:`，也不读 JSON 应答体里的数字 `code` 与错误种类名：状态数字是共享分类器结合应答体判断用的数据，读成关键词会把「429 加欠费」读成限流、把「403 加 rate limiting」读成密钥被拒、把任何 404 读成「模型不存在」并给出 Ollama 的步骤，中文欠费话在 JSON 里常以 `\uXXXX` 转义出现，也只有读解码后的句子才认得。供应商没给话（空体、`{}`、只有 `code` 或种类）时，状态就是它说的全部，读异常文本，前缀里的状态数字随之可读（裸 404 读成「模型不存在」卡，与旧栈对 OpenAI 兼容端点的读法一致）；其他异常（`httpx`、SDK）读文本加类名。504 在关键词族之后读成 `timeout` 卡（网关等不到模型，建议开流式），分类器仍把 504 归 `overloaded`，故障转移不变。

`format_error` 在异常没有任何供应商应答时（客户端库在发请求之前就抛出的失败，例如缺少服务商前缀、参数不被支持）不引用库文本：调用方给了 `ErrorContext.model_name` 时用 `format_error_model` 词条（点出请求发往的模型，处理步骤指向「设置 > 模型服务」），没有模型信息时用不含占位符的 `format_error_generic`（结果的 `error_type` 仍是 `format_error`，恢复按钮与上游消费者不受影响）；`unknown` 是兜底，可以展示整理后的异常文本。各语言目录里引用原话的词条一律使用 `{error_message}` 占位符（引擎只填这一个参数，目录里写成别的名字会让原文被静默替换为空串）。守护测试：`tests/agent/errors/diagnostics/test_unknown_diagnostic_copy.py`（占位符）、`test_provider_message_text.py`（整理管线）、`test_provider_failure_diagnostics.py`（各种应答形态与客户端侧失败）、`test_transport_failure_cards.py`（关键词族读供应商的话而不读传输层前缀与 JSON 字段：429 加欠费是账单卡，403 加 rate limiting 是限流卡，404 的话没提模型时不是模型卡，没有话的 404 是模型卡，504 是超时卡）、`test_classified_failure_diagnostics.py`（分类器认得的每种失败都有自己的卡片，含传输层产出的 Anthropic、Gemini、DeepSeek 密钥失败，以及供应商策略拦截、订阅档位门槛、WAF 质询不被关键词族误读）、`test_data_shaped_provider_text.py`（数据形正文不被展示，方括号标签开头的话照常展示）、`tests/toolkits/llms/errors/test_error_payload.py`（应答读取）、`test_normalize.py`（嵌套过深的上游应答不让分类失败）、`test_locale_placeholder_parity.py`（中文目录的键集与英文目录一致，缺键会静默退回英文）。

目录文案的通用约定：`user_message`、`resolution_steps`、`rate_limit_wait_step` 原样展示给最终用户（网页端错误卡片、可信所有者私聊的渠道回复），因此不出现配置标识符（`snake_case` 参数名、`UPPER_SNAKE` 环境变量、`*Config` 类名）与库内部概念（LiteLLM、调试开关）；需要用户操作时指向产品里看得见的入口，例如「设置 > 模型服务」「设置 > 模型服务 > 默认模型」；错误卡只在这一轮的恢复手段（回合内重试、故障转移）已经用尽或不适用之后出现，所以文案只陈述失败与用户能做的事，不承诺系统接下来的重试或切换；只有动作正在发生时发出的非致命步骤（`tool_call_retry`、`text_continuation`）可以用进行时。英文目录由 `tests/agent/errors/diagnostics/test_diagnostic_copy_makes_no_promise.py` 守护，其余语言是它的译文。入口名称与前端菜单文案的一致性由 server 侧 `tests/integration/test_diagnostic_copy_ui_labels_i18n_sync.py` 对中英两种语言逐一守护。该约定对每种错误类型、每份语言目录由 `tests/agent/errors/diagnostics/test_diagnostic_copy_has_no_identifiers.py` 守护。

#### 3. DiagnosticResult结构

```python
@dataclass(frozen=True)
class DiagnosticResult:
    error_type: str  # 错误类型（如 "rate_limit"）
    user_message: str  # 本地化用户消息
    resolution_steps: list[str]  # 恢复步骤建议
    locale: str  # 请求的语言（en/zh-CN 等）；文案按 `locale_chain()` 取，区域变体（`en-GB`）读到其语言的文案，繁体请求读 `zh-TW` 文案（捆绑目录没有繁体目录，读简体）
```

### 前端错误处理

#### 支持的语言

前端 locales 提供中英两种语言（`en`/`zh`），`errors` section 含常见错误分类的 message/hint 翻译。

#### 前端消费链路

- `agentControlEvents.ts`：收到 ERROR 事件 → 优先消费后端 `diagnostic_result`（`user_message` + `resolution_steps`），`diagnostic_result` 缺失时 fallback `getUserFriendlyError(error_kind, rawError)`
- `streamHelpers.ts` `getUserFriendlyError()`：`wake_turn_failed` 取语言包词条，`concurrency_limit` 特判中英双语消息，其余分类原样返回原始错误
- `ProgressSteps.tsx`：渲染错误 UI（红色区域 + 重试历史）与恢复按钮；只渲染带 `url` 的恢复动作（`/` 开头跳站内页，其余新标签页打开），没有落点的动作（如 `wait`、`retry`）点了也无处可去，不渲染成按钮

```typescript
// streamHelpers.ts 真实实现（简化）
export async function getUserFriendlyError(
  errorKind: ErrorKind | undefined,
  rawError: string,
): Promise<FriendlyError> {
  if (errorKind === 'wake_turn_failed') {
    return { message: translateI18nKey('chat.wakeupNotice.failed') };
  }
  if (errorKind === 'concurrency_limit') {
    const isZh =
      typeof document !== 'undefined' && document.documentElement.lang?.startsWith('zh');
    return {
      message: isZh
        ? '并发会话已达上限，无法接收新请求。请先结束部分运行中的任务后重试。'
        : 'Concurrency limit reached; the request could not be accepted. Please finish or stop some running tasks and retry.',
    };
  }
  return { message: rawError };
}
```

### 类型安全保证

- **后端**：`ErrorKind` enum（`toolkits/llms/errors/classifier.py`）+ `DiagnosticResult` dataclass（`diagnostics/types.py`）
- **前端**：`ErrorKind` type + `ErrorStreamEvent` interface（TypeScript）
- **SSE字段同步**：
  - `error_kind: string`
  - `error_type: string`
  - `failover_reason: string`
  - `diagnostic_result: { error_type, user_message, resolution_steps, locale }`（本地化诊断结果；要么四个字段齐全，要么整个字段缺省，不发空对象：前端读 `resolution_steps.length`，空对象会让错误卡不出现）
  - `recovery_actions?: RecoveryAction[]`（`{ id, label, url }`，本地化恢复按钮）
  - `cooldown_remaining_ms?: number`

### 扩展业务层自定义翻译

```python
# 业务层可注册/合并自定义翻译（LocaleManager.register_translations）
from myrm_agent_harness.agent.errors.diagnostics.i18n import get_locale_manager

get_locale_manager().register_translations(
    "zh-CN",
    {"rate_limit": {"user_message": "API 请求频率受限", "resolution_steps": ["可升级 API 计划或切换模型"]}},
)
# 或通过环境变量 MYRM_LOCALES_DIR 指定自定义 locale JSON 目录（扁平键 `<error_type>_user_message` / `_resolution_steps` / `_wait_step` 与 cooldown_hint_* 自动展平）
# 限流诊断只说一次等待：供应商给出等待时长时，消息里已有该时长，resolution_steps 不含通用的 rate_limit_wait_step；
# 没有给出时它排在 resolution_steps 之首。自定义目录没有 rate_limit_wait_step 时，resolution_steps 就是目录里的步骤。
# 自定义文案里 str.format 不认的模板（如 `{}`、`{model`、`{x[a]}`）视为该语言没有这条文案：按回退链取下一种语言（先同语言的其他目录，最后英文）并记一条带异常栈的 WARNING，错误卡保持完整；
# 步骤列表里只要有一步无法渲染，整个列表回退；回退链上的语言都无法渲染时按缺失翻译处理。
```

---

## 相关文件

### 工具错误处理

| 文件 | 角色 |
|------|------|
| `utils/errors.py` | ToolError 定义、format_error_message、ModelOutputValidator |
| `toolkits/browser/exceptions.py` | BrowserError 异常树（含智能诊断） |
| `toolkits/web_search/core/exceptions.py` | WebSearchError 异常树（含 `kind`、`declared_final`、`retryable` 信息） |
| `agent/middlewares/tooling/_tool_helpers/helpers.py` | 工具异常格式化（`format_tool_error`：format_for_llm 协议 + 脱敏兜底） |
| `agent/streaming/event_handlers.py` | 事件转换入口（`status=="error"` 的 ToolMessage 交给 `tool_error_events.py`） |
| `agent/streaming/tool_error_events.py` | 错误事件转换（ToolMessage → 错误步骤事件与限额事件；用户可见文本的剪裁与脱敏） |
| `toolkits/code_execution/executors/common/error_handler.py` | Sandbox 错误处理装饰器 |

### LLM错误本地化

| 文件 | 角色 |
|------|------|
| `toolkits/llms/errors/classifier.py` | LLM错误分类器（`classify_error()`，`ErrorKind` enum） |
| `toolkits/llms/errors/normalize.py` | 把异常读成状态码、响应体与一段小写文本供分类器匹配（含聚合网关放在 `error.metadata.raw` 里的上游错误）；上游应答只经 `parse_json_object` 解析，嵌套过深或被截断的应答只损失细节，不会让分类抛错 |
| `toolkits/llms/errors/error_payload.py` | 供应商应答的唯一读取点：异常链遍历、响应体提取、供应商原话（`provider_error_message`）、JSON 对象解析（`parse_json_object`）与数据形文字判定（`is_json_shaped`），归一化、重试窗口与诊断共用 |
| `toolkits/llms/errors/error_types.py` | 三层分类体系（RecoverabilityLevel / FailoverReason / ProbePolicy） |
| `agent/errors/diagnostics/engine.py` | `LLMErrorDiagnostic`：LLM 异常 → 本地化 `DiagnosticResult` |
| `agent/errors/diagnostics/provider_words.py` | 供应商的话：关键词族读的文字（`keyword_text`：传输层失败读供应商那句话，不读前缀与 JSON 字段）与卡片引用的一行原话（`provider_message`、`error_text`，含整理管线 `_present`） |
| `agent/errors/diagnostics/catalog_result.py` | `build_catalog_result`：错误类型 → 本地化 `DiagnosticResult` 的唯一装配点 |
| `agent/errors/diagnostics/transport_diagnosis.py` | TLS 与连接类诊断（`diagnose_transport`），自定义端点的服务名、端口推断 |
| `agent/errors/diagnostics/account_diagnosis.py` | 余额、供应商策略与密钥类诊断（`diagnose_account`） |
| `agent/errors/diagnostics/recovery_actions.py` | 恢复按钮目录：`api_key` / `billing` / `model` 等有单击修复的错误类型 → 本地化 `{id, label, url}` |
| `agent/errors/diagnostics/types.py` | `DiagnosticResult` / `ErrorContext` 数据结构 |
| `agent/errors/diagnostics/i18n/manager.py` | `LocaleManager`（locale 检测 + 捆绑 JSON + `register_translations()` 扩展） |
| `agent/errors/diagnostics/i18n/__init__.py` | `get_locale_manager()` 全局单例 |
| `agent/streaming/stream_fatal_error.py` | LLM异常捕获（`_emit_fatal_error`，经 `StreamExecutor` 多继承使用）+ `classify_error()` + SSE推送 |

### 前端错误渲染

| 文件 | 角色 |
|------|------|
| `myrm-agent-frontend/src/store/chat/messageStream/streamHelpers.ts` | 前端错误事件消费 + getUserFriendlyError() |
| `myrm-agent-frontend/src/store/chat/types/agentStream/part1.ts` | `ErrorKind` type + `ErrorStreamEvent` interface 定义 |
| `myrm-agent-frontend/locales/*.json` | 中英翻译文件（en/zh，errors section 含错误分类翻译） |
| `myrm-agent-frontend/src/i18n/config.ts` | next-intl配置（支持的locales） |
| `myrm-agent-frontend/src/components/features/message-box/progress-steps/ProgressSteps.tsx` | 错误 UI 渲染 |
