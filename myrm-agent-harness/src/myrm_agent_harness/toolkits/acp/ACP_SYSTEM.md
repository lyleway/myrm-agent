# 外部 Agent 驱动层设计方案（ACP、CLI、app-server 三条通道）

> 委派外部 Agent 的 Runtime 分层，横切能力开箱即用。ACP（Agent Client Protocol）只是三条通道之一，另两条是 CLI 与 Codex app-server，哪个 Agent 走哪条由 `drivers` 契约决定（见 §3.1）；文件名与包名里的 `acp` 不代表本层只有 ACP 一条通道。入站 ACP 服务（IDE 驱动 Myrm）在 `agent/acp/`，不在本包。

---

## 1. 设计原则

- **Runtime 独立层**：对外部 Agent 统一抽象为 `RuntimeBackend`（ACP / CLI / app-server）
- **禁止过度设计**：每个组件有明确职责
- **Python 原生**：asyncio、Protocol、dataclass、StrEnum，无额外编排框架依赖
- **入站与出站分包**：IDE ↔ 宿主 Agent 桥接（`agent/acp/` 的 server.py / bridge.py / event_translator.py）与本包互不依赖，`toolkits` 也不允许依赖 `agent`（架构测试守住）

---

## 2. 架构总览

```
╔═══════════════════════════════════════════════════════════════╗
║                     外部 Agent 驱动层架构                     ║
╠═══════════════════════════════╦═══════════════════════════════╣
║  入站 (agent/acp/)            ║  出站 Runtime (runtime/)      ║
║  server.py                    ║  RuntimeBackend Protocol      ║
║  bridge.py                    ║  ├─ AcpRuntime + AcpCallback  ║
║  event_translator.py          ║  ├─ CliRuntime                ║
║  mcp_converter.py             ║  └─ CodexRuntime              ║
╠═══════════════════════════════╩═══════════════════════════════╣
║                    横切关注点 (core/)                          ║
║  types.py · core/probe                                       ║
║  core/BackendDetector                                         ║
╚═══════════════════════════════════════════════════════════════╝
```

---

## 3. 核心模块设计

### 3.1 RuntimeBackend Protocol（核心抽象）

**价值**：将 ACP 协议连接与 CLI spawn 统一为一个接口，新增后端只需实现这个 Protocol。

```
RuntimeBackend (Protocol)
├── name: str                                    # 后端标识
├── capabilities: BackendCapabilities            # 能力声明
├── is_alive: bool                               # 存活检查
├── run_turn(prompt, session_id, **) -> AsyncGenerator[RuntimeEvent]  # 核心执行；消费方提前停止时用 aclosing 关闭
├── cancel(session_id) -> None                   # 取消当前轮次
├── resume(session_id) -> bool                   # 恢复会话
├── get_info() -> BackendInfo                    # 后端元数据
└── close() -> None                              # 关闭连接
```

**设计亮点**：
- `cancel()` — 完整的生命周期控制，用户可中断长任务
- `get_info()` → `BackendInfo` — 后端元数据（版本、能力、状态），支持运行时能力查询

**BackendCapabilities**：
- `supports_resume`：是否支持会话恢复
- `supports_mcp`：是否支持 MCP Server 注入
- `supports_streaming`：是否支持流式传输
- `supports_tools`：是否支持原生工具调用
- `supports_permission_requests`：`safe` 下是否会把权限请求交给回合的 `PermissionBroker`（Claude CLI、ACP 后端——含 Gemini、Qwen——与 Codex app server 为真）
- `supports_images`：是否接收随回合附带的图片文件（`run_turn(images=…)`；`CliRuntime` 对 Claude 为真、其余 CLI 为假；`CodexRuntime` 恒为真（图片以文件路径写进 `turn/start`）；`AcpRuntime` 恒为真，是否真的发送由该 agent 在 `initialize` 里声明的 `promptCapabilities.image` 决定；Qwen 另按它自己配的模型名决定是否把图交给模型，见「图片传递」）
- `supports_roots`：是否接收随回合附带的额外目录（`run_turn(roots=…)`；`CliRuntime` 对 Claude 为真、其余 CLI 为假；`CodexRuntime` 恒为真（`allow_all` 回合把目录并进沙箱的可写根）；`AcpRuntime` 恒为真，是否真的交出由该 agent 在 `initialize` 里声明的 `sessionCapabilities.additionalDirectories` 决定，契约标了 `roots_at_create_only` 的 agent（Kimi Code）不交，见 §6「额外目录」）

**3 种实现**：

| Runtime | 协议 | 适用场景 |
|---------|------|---------|
| AcpRuntime | ACP JSON-RPC (stdin/stdout) | 原生就说 ACP 的 Agent（Gemini `--acp`、Qwen `--acp`、opencode `acp`）与 ACP 桥接器（claude-agent-acp / acpx） |
| CliRuntime | spawn CLI + NDJSON 解析（含 reasoning/usage/工具调用）；Claude 经 CLI 自己的会话 id 跨回合续接 | Claude Code（开箱即用）与其他打印 NDJSON 或纯文本的 CLI |
| CodexRuntime | 常驻 `codex app-server` 进程，stdin/stdout 上的 JSON-RPC：一个对话一个线程（thread），一条提示词一个回合（turn），审批策略与沙箱随每个回合给出 | Codex |

**已知 Agent 走哪条通道由契约决定**：`drivers` 契约（`DriverSpec.transport`）规定 Claude Code 每回合拉起进程（`cli`），Gemini、Qwen 走 ACP（`acp`），Codex 走它自己的 app server（`app_server`）。命令恰好是这个 Agent 的可执行文件名（任意路径、任意扩展名）时，`RuntimePool.register` 用契约的通道，配置里存下的 `type` 改不了它（配置里把 `gemini` 写成 `cli` 也走 ACP，并记 INFO `pool_transport_by_contract`）；名字里只是带着 `claude` / `gemini` 的适配器或包装脚本（`claude-code-acp`、`gemini-wrapper`）没有契约，保持配置里的通道与参数。

**契约是已知 Agent 的唯一真相源**：叫什么（`title`）、从哪个 npm 包安装（`npm_package`，安装器只读这里）、添加时的默认名与给模型看的描述、凭据与登录命令、通道与启动参数、权限旗标（`PermissionFlags`：宿主拥有、会从配置参数里拿掉的旗标）与 CLI Agent 各权限模式对应的参数、是否只在受信任文件夹里才连 MCP 服务（`mcp_needs_trusted_folder`）、只带着后端名的命令按子串还是按词认出它（`match_whole_word`：默认子串，名字很短的 Agent 声明按词，免得 `copilot` 被当成 `pi`），都是同一条 `DriverSpec` 的字段；设置页的快速添加、已知命令判断、权限说明与受信任文件夹提示由服务端 `GET /external-agents/catalog` 下发的这些字段派生（目录是静态契约，不等安装与登录探测），不在前端另存一份列表。加一个 Agent 就是在 `drivers/registry.py` 加一条；自相矛盾的条目（ACP Agent 没有「会问」的会话模式、CLI Agent 有的权限模式没有对应参数、不走 ACP 的 Agent 带最低版本、空标题、两个 Agent 同名或同默认名）构造时就报错，让 harness 在 import 时失败而不是等到有人第一次启动它。ACP Agent 的最低版本是契约的字段（`DriverSpec.minimum_version`，只有 ACP Agent 可以有；Gemini 为 0.68.0，CI 的 `gemini-floor` 从注册表读）：它们共用同一个运行时，哪个旧版本不能用是各个 Agent 自己的事实。Codex 的最低 server 版本不在契约里：它是运行时所讲协议的下限（`runtime/codex/protocol.py::MINIMUM_SERVER_VERSION`，CI 的 `codex-floor` 从那里读），不是某个 Agent 的属性。

**BackendInfo**：
```
BackendInfo
├── name: str
├── version: str | None
├── backend_type: "acp" | "cli" | "app_server"
├── status: "ready" | "starting" | "error" | "stopped"
├── capabilities: BackendCapabilities
└── metadata: dict[str, object] | None
```

### 3.2 RuntimeEvent（统一事件模型）

```
RuntimeEvent (frozen dataclass)
├── type: RuntimeEventType
├── data: dict[str, object]
├── session_id: str
└── timestamp: float
```

**RuntimeEventType 枚举（8 种）**：

| 事件类型 | 说明 | data 字段 |
|---------|------|----------|
| `text_delta` | LLM 文本增量 | content: str |
| `reasoning_delta` | 思维链增量 | content: str |
| `tool_start` | 工具调用开始 | tool_name, tool_input, tool_call_id, summary（一行摘要，可为空）, parent_tool_call_id（仅子 Agent 做的调用有：启动它的那次调用的 id） |
| `tool_result` | 工具调用结果 | tool_call_id, output（CLI 后端截断到 2000 字符）, is_error, parent_tool_call_id（同上） |
| `usage_update` | Token 用量更新 | input_tokens, output_tokens, cache_read, cache_write |
| `status_update` | 后端状态变化 | status: str, message: str &#124; None |
| `error` | 错误事件 | error: AcpError |
| `done` | 会话结束 | stop_reason, total_usage |

**设计亮点**：
- `reasoning_delta` — 支持思维链展示
- `usage_update` — 实时 Token 监控
- `status_update` — 后端状态变化通知（starting, compacting, reconnecting 等），UI 可精确展示后端状态；会话连续性通知由 `status_updates.ContinuityStatus` 定义：`session_expired`（CLI、Codex 或 ACP Agent 已不认识上次的会话，或上次的会话属于另一个账号，本回合改开新会话）与 `session_workspace_changed`（工作目录变了，不续接），宿主据此提示用户而不是当作错误；图片没有交给 agent 时（后端不收图，或 ACP agent 没声明 `promptCapabilities.image`）回合以一条 `images_not_sent`（`status_updates.IMAGES_NOT_SENT_STATUS`，带 `images` 张数）开头，由 `status_updates.images_not_sent_event` 构造，宿主据此如实告诉用户；额外目录没有交给 agent 时（后端不收，或 ACP agent 没声明 `additionalDirectories`）回合以一条 `roots_not_attached`（`status_updates.ROOTS_NOT_ATTACHED_STATUS`，带 `roots` 个数）开头，由 `status_updates.roots_not_attached_event` 构造，同样让宿主如实告诉用户 agent 只在工作目录里干活
- `done` 的 `stop_reason` 由 `status_updates.StopReason` 认得：`max_tokens`（输出被截断）、`max_turn_requests`（Agent 自己的回合上限）与 `refusal`（Agent 拒绝继续）是人需要知道的提前结束，各对应一条只带标题的通知（`max_tokens`、`turn_limit`、`refusal`），`end_turn` 与 `cancelled` 不产生通知，不认得的取值按没有原因处理；经 delegate 工具返回给调用模型的结果末尾另加一行注记（`delegate_report.STOP_NOTES`），免得把半截回复当作整段。Gemini 0.71.1 与 Qwen 0.29.1 在下面这些情形里不报告这几个取值：脚本化的模型把回答以 `length`、`content_filter`（Qwen）或 `MAX_TOKENS`、`SAFETY`、`RECITATION`（Gemini）收尾时，两家都以 `end_turn` 结束提示，所以这些情形下它们的回合不出现 `max_tokens`、`refusal` 的通知，被截断或被拒的回答读起来是正常结束
- 权限请求不是事件：它是回合内的一次问答，由 `PermissionBroker` 回答（见 3.4），所以事件流里没有它

### 3.3 结构化错误体系

```
AcpErrorCode (StrEnum)
├── AUTH_FAILED         # 凭据缺失或被拒（Claude 没登录或 API 回 401、Codex 的 401；CLI 连续重试 401 时运行时提前结束回合）
├── BACKEND_NOT_FOUND   # CLI 未安装（拉起进程时程序不存在）
├── TIMEOUT             # 整个回合超过 timeout_seconds
├── RATE_LIMITED        # 超频
├── PROCESS_CRASHED     # 进程崩溃
├── CANCELLED           # 用户取消
└── UNKNOWN             # 未知错误

AcpError (frozen dataclass)
├── code: AcpErrorCode
├── message: str
├── retryable: bool
└── details: dict[str, object] | None
```

**价值**：生产系统必须有结构化错误码，上层可根据 `retryable` 自动重试，根据 `code` 精准定位问题。

### 3.4 PermissionBroker（权限请求的宿主入口）

**价值**：外部 Agent 要做超出读取的事时，由宿主让人逐条决定。框架只给一个窄协议，不依赖任何审批实现，所以宿主以外的使用者（脚本、另一套产品）同样能接入。

```
PermissionBroker (Protocol)
└── decide(request: PermissionRequest) -> PermissionVerdict    # 等人决定；人要多久由宿主定

PermissionRequest (frozen dataclass)   # agent、session_id（宿主给该回合的 id）、tool_name、kind、title、input、paths、tool_call_id
PermissionVerdict (frozen dataclass)   # allowed；message 是拒绝的理由，只有能被告知的 Agent 才收到
```

**`TurnPermissions`（`runtime/turn_permissions.py`）**：把宿主的 broker 包成回合内可放心使用的版本，后端不必再处理四件事：

- broker 抛异常按拒绝处理（记 `permission_broker_failed` WARNING）；
- broker 回答「允许」时，请求点名的每个文件的 `realpath` 要与询问之前一致；询问期间目录被换成指向别处的符号链接，这个允许被收回、按拒绝处理（记 `permission_allow_withdrawn` WARNING，`reason=place_changed`），并告诉 Agent 点名的文件现在通向与询问时不同的地方；
- 等人决定期间，回合的时间上限（`timeout_seconds`，即 Agent 干活的时间）暂停，人答复后剩余预算原样恢复——人想多久由宿主的 broker 定，不会把干活的时间花在等人上；
- 回合结束时仍在等的请求被取消，此后到达的请求直接拒绝，不会再有人被问一个已经结束的回合。

没有 broker 的回合（定时、后台任务）没有人可问：`safe` 下的 Agent 只能读取。

### 3.5 权限模式（permission_mode）

**两种模式**（`PermissionMode = Literal["safe", "allow_all"]`，库默认 `safe`）：

- `safe`：外部 Agent 不经人同意不能改任何东西。能询问的 Agent 逐条询问，不能询问的 Agent 只能读取。
- `allow_all`：Agent 无人值守地做事。

模式名只有这两个；宿主存下来的其他取值（如 `ask`、`bypass`）不属于库，由业务层在读取处归为 `safe`。

**`safe` 怎么问**，按后端（`BackendCapabilities.supports_permission_requests` 声明该后端会不会问）：

| 后端 | `safe` 的做法 | 没有 broker 时 |
|------|--------------|----------------|
| ACP（`runtime/acp/permission_policy.py::AcpPermissionPolicy`） | 读类动作（`read` / `search` / `think`）直接放行；其余每个 `session/request_permission` 变成一条 `PermissionRequest` 交给 broker，答复映射回 Agent 自己给的 allow / reject 选项（没有合适的选项就取消并记 `acp_permission_no_matching_option`）。人同意过的编辑记下它点名的文件，随后的 `fs/write_text_file` 不再问第二次；Agent 不先请求权限、直接写文件时，写之前问一次 | 拒绝（`acp_permission_refused_unattended`） |
| Claude CLI（`runtime/cli/permission_bridge.py::PermissionBridge`） | `--permission-mode default` 加 `--permission-prompt-tool`：本回合起一个只监听 127.0.0.1 的 MCP 端点（端口由系统分配、每回合随机 bearer token、`0600` 的 `--mcp-config` 文件，回合结束即清除），Claude 把每个需要权限的工具调用交给它的 `approve(tool_name, input, tool_use_id)`，答案是 Claude 照办的 JSON：`allow` 带原输入，或 `deny` 带模型会读到的理由 | 不起端点，Claude 保持 `default` 的拒绝 |
| Codex（`runtime/codex/approvals.py::ApprovalResponder`） | 每个回合以审批策略 `on-request` 加只读沙箱启动（Codex 自己的 Read Only 预设）：只读动作在沙箱里静默运行，写入、联网、补丁与沙箱外的命令由 Codex 发来审批请求，变成一条 `PermissionRequest` 交给 broker，答复回给 Codex 的 accept / decline（补丁的每处改动带一段有界的摘录）；回合被停止时仍在等的请求答复 cancel，立即结束等待；MCP 工具调用的审批同样交给 broker。是否升级请求由模型决定：脚本化模型的真二进制测试覆盖了升级（`test_a_command_beyond_the_sandbox_asks_as_an_execution_and_runs_once_allowed`）与不升级（`test_a_command_that_writes_without_asking_for_more_fails_in_the_sandbox`）两条路径，真实模型在只读沙箱里是否会去申请没有验证 | 策略 `never` 加只读沙箱，只能读取；没有 broker 或 `allow_all` 时收到的任何请求都被拒绝并记 `codex_approval_refused` |

**ACP 启动参数**：ACP 通道的审批只由宿主策略回答。已知的 ACP Agent（Gemini、Qwen、Kimi Code、OpenCode）按契约启动：`--acp --approval-mode default`，其后才是配置里的参数；配置里写的 `--yolo`、`-y`、`--approval-mode` 这类让 Agent 自己跳过询问的旗标（连同取值，`--flag=value` 写法也认）会被去掉，并记 WARNING `acp_approval_flags_dropped` 写明去掉了什么。Pi 经适配器 `pi-acp` 启动，它没有审批旗标，启动时不加任何参数。pi-acp 新建会话后发一段启动横幅（响应 `_meta.piAcp.startupInfo` 里的同一段文字，随后以一条消息块发出）：宿主只在该会话的第一条消息恰好等于它时丢弃，其余消息一律保留（`runtime/acp/callback.py`）。显式写出 `--approval-mode default` 不是多余的。实测（Gemini 0.71.1、Qwen 0.28.6，隔离的 HOME 与工作区、假密钥、不调用模型）：只给 `--acp` 时，会话模式由 Agent 自己的设置决定——Gemini 设置里的 `general.defaultApprovalMode: auto_edit` 得到 `autoEdit`（Gemini 只在它信任的目录里认这条设置），Qwen 设置里的 `tools.approvalMode: yolo` 得到 `yolo`，Qwen 不设置时的默认是由模型判断的 `auto`——这些都是不问宿主就动手；带上这个旗标，不论设置怎么写都报告 `default`。`safe` 下运行时还核对 Agent 打开的每个会话报告的当前模式（见下一段）。不用 `plan`：那会把会询问的 Agent 变成只会拒绝的 Agent。配置里存着的 `--output-format stream-json` 不会让两者启动失败。登录被拒（`session/new` 以 ACP 的 `auth_required`，即错误码 -32000 回答）时，回合以 `AUTH_FAILED` 结束并带 Agent 自己的话。未知命令（认的是可执行文件名本身，名字里带 `claude` / `gemini` 的包装脚本也算未知）的参数原样启动。契约点名适配器的 Agent（`DriverSpec.adapter`：自己不说 ACP，由一个桥接包代说）认的是两个名字：配置里写 Agent 自己的命令（`pi`）时，启动的是它旁边的适配器文件（`pi-acp`，扩展名照旧，`AcpLaunch.executable`），写适配器的名字就原样启动；两种写法的参数都按这个 Agent 的契约处理（入口参数可以为空，免询问旗标照样去掉）。

**`safe` 下的会话模式**（`runtime/acp/ask_mode.py`）：`safe` 的根基是 Agent 自己报告的会话模式，所以运行时在 Agent 打开会话后核对它（`session/new`，以及续接的 `session/resume`、`session/load`）：会话处在「会询问宿主」的那个模式，回合才往下跑。这个模式由 `expected_ask_mode` 给出，是契约的（`DriverSpec.acp_ask_mode`，Gemini、Qwen、Kimi Code 为 `default`，OpenCode 为 `build`；OpenCode 的 `build` 默认直接写，只有宿主写入的权限配置让它逐项询问，见 §3.8 环境基线中的「宿主独占的变量」），或者对契约之外的 ACP 命令，是 `RuntimeConfig.ask_mode`：宿主运营者对这个命令的声明，只有 ACP 命令可以有，已知 Agent 再给一个会让 `RuntimePool.register` 抛 `ValueError`，空白的名字让 `RuntimeConfig` 抛 `ValueError`。Agent 的报告读自 `modes`（`SessionModeState`）；没有 `modes` 就读 `configOptions` 里第一个 `category` 为 `mode` 的下拉项（分组的选项会展开）；两者都有时以 `modes` 为准。已在该模式就直接往下走；不在就用 `session/set_mode`（`modes`）或 `session/set_config_option`（`configOptions`）改回并记 WARNING `acp_session_mode_reset`，用 `configOptions` 改时回答里的新状态必须真是该模式。这些情形运行时拒绝这个会话，回合以带原因的错误结束并停掉 Agent，不带着一个不问的 Agent 往下跑：命令不在契约内又没有声明 `ask_mode`；Agent 既不报告 `modes` 也不报告 mode 选项；它的清单里没有那个模式；改不回来（请求出错，或回答里仍是旧模式）。运行中的 Agent 已持有的会话在打开时核对过，不再重复。实测（Gemini 0.71.1、Qwen 0.28.6、OpenCode v2.3.2，隔离的 HOME、假密钥、不调用模型）：Gemini 只报告 `modes`，Qwen 报告 `modes` 与 `configOptions`（`mode`、`model`、`workflow_mode`），OpenCode 只报告 `configOptions`（`model` 与取值为 `build`、`plan` 的 `mode`）；Qwen 经 `session/load` 续接的会话同样带着模式（`test_real_acp_sessions.py`）。核对的是会话打开时的模式：Agent 自己在回合里切走模式（`current_mode_update`）不在这里拦截。OpenCode v2.3.2 的 `build`、`plan` 都不是会询问的模式（脚本化的模型实测）：`build` 下 `write` 不经宿主直接写出文件，`plan` 自己拒绝写它的计划目录之外的文件、也不问宿主；只有 `permission` 被设为 `ask` 时（用户的 OpenCode 配置，或宿主写入的 `OPENCODE_CONFIG_CONTENT`）才经 `session/request_permission` 询问宿主；契约里的 OpenCode 靠宿主写入的配置做到这一点，所以它的 `acp_ask_mode` 是 `build`；契约之外的命令没有这份配置，不要把 `build` 声明成 `ask_mode`。契约也可以声明 Agent 根本没有会询问宿主的模式（`DriverSpec.acp_no_ask_proof`，与 `acp_ask_mode` 二选一，两个都给或都不给构造时就报错）：没有任何会话报告能证明它在询问，所以 `safe` 只凭契约就被拒绝（`ask_mode.py::ask_proof_refusal`）——回合在启动 Agent 之前就以 `UNKNOWN` 结束（`reason` 为 `no_ask_proof`），消息写明改用 `allow_all`，预检同样返回 `ASK_MODE_UNAVAILABLE` 而不拉起进程；`allow_all` 照常运行。

`allow_all`：ACP 自动选 Agent 所列的 allow 选项；CLI 用各自的放行档位（Claude `bypassPermissions`）；Codex 为策略 `never` 加用户自己的 workspace-write 沙箱（`config/read` 读出的 `[sandbox_workspace_write]` 设置，没写就是 Codex 的默认），受沙箱约束而不问人，需要沙箱外权限的动作直接失败。ACP 的 Gemini / Qwen 在 `allow_all` 下仍以 `default` 启动，由宿主策略答应每一个请求，不再靠 `--approval-mode yolo`。

**文件回调说真话**（`runtime/acp/callback.py`）：宿主只向 Agent 提供 `fs/write_text_file`（`client_capabilities()` 在 `initialize` 里宣告 `fs.readTextFile: false`、`fs.writeTextFile: true`、`terminal: false`）。写只服务工作区内的文件，按字节写，所以 Agent 写下的就是落盘的（含换行符）；工作区外的路径、被拒绝的写入与失败都以 JSON-RPC 错误如实告诉 Agent；`safe` 下每个文件第一次写之前先问宿主，人在编辑审批里已经允许的文件不再问第二次。权限请求可以省略 Agent 在工具调用开始时说过的字段（ACP 允许请求只带调用号）：宿主按调用号记住回合里每个调用的通知（`tool_calls.py`），请求省略的字段从中补齐，请求明确给出的字段保持原样。`safe` 下写类调用完成时若没有宿主给出的许可，记 WARNING `acp_unapproved_write` 并以 `unapproved_write` 状态更新告诉界面，回合照常继续：Agent 已经写了，这只是可见性，不是拦截。不提供读：Agent 与宿主共用同一块磁盘，宿主的读只是第二个读者，而且不是每个 Agent 都认得「读不到」这个错误——Gemini 0.71.1 靠读文件区分新文件与已有文件，把「资源不存在」当作失败，于是连新文件都建不了（实测见下）。

**Claude 权限询问的真二进制事实**（claude 2.1.330，`tests/toolkits/acp/runtime/cli/test_real_claude_permission_prompt.py`；真 `claude -p` 由脚本化的假 Anthropic API 驱动，不登录、不调用真实模型）：

- `approve` 返回一个文本块，内容是 `{"behavior":"allow","updatedInput":<input>}` 或 `{"behavior":"deny","message":…}`；拒绝的 `message` 以 `is_error: true` 的 `tool_result` 到达模型。
- Claude 自己在 60 秒后拒绝一条权限询问，没有任何答复时 300 秒后也会拒绝；只有 `--mcp-config` 里该服务器条目的 `timeout`（毫秒）能同时解除这两个上限（`MCP_TOOL_TIMEOUT` 环境变量只解除 60 秒，所以不用它）。桥接把它设为一天（`_PROMPT_TIMEOUT_MS`）：人要多久由宿主的 broker 定，回合结束时等待随之结束。
- 实测一次 310 秒后才答复的询问仍被等到并执行（该测试耗时 311.5 秒，超过项目的 300 秒默认超时，所以单独标了 420 秒）；一天这个取值本身没有被等满过。

**批准之后工作区变了**（claude 2.1.334、codex 0.173.0；`tests/toolkits/acp/runtime/cli/test_real_claude_permission_prompt.py`、`tests/toolkits/acp/runtime/codex/test_real_codex_link_swap.py`、`tests/toolkits/acp/runtime/test_turn_permissions.py`）：宿主按 Agent 询问时的路径作判断，答复到达时那条路径可能已经通向别处。测试在答复之前把一个空目录换成指向别处的符号链接，再看批准之后的写入。CLI 自己的把关各不相同：Claude 批准之后会再核对一次父目录的符号链接解析，目录已被换成链接时拒绝写入（`is_error` 的 `tool_result`，`its parent-directory symlink resolution changed after permission was checked`），macOS 与 Linux 都是如此；Codex 的补丁在 macOS 上写入失败，在 GitHub 托管的 Linux（ubuntu-24.04）上却照批准写进了链接指向的目录。所以这条保证不能指望 CLI：`TurnPermissions` 在询问之前记下请求点名的每个文件的 `realpath`，broker 回答「允许」之后再算一次，不一样就收回允许、按拒绝处理。不换链时两者都照常落盘（对照用例）；拒绝与 broker 出错本来就不放行，不受影响。换链得先能建链：Codex 的 `safe` 沙箱只读，命令建不出符号链接（退出码 1，不出审批）；`allow_all` 的 workspace-write 沙箱允许经链接写进可写根之内、拒绝经链接写进根集之外；Claude 的 `ln -s` 命令先问宿主（`kind` 为 `execute`），拒绝后不执行。残余是宿主最后一次核对到 CLI 自己写盘之间的毫秒级窗口：写盘的是 CLI 而不是宿主，这个窗口宿主关不死；宿主的「总是允许」规则经同一扇门，同样先核对再放行。这是这两个版本上的实测，不是 CLI 的承诺，换版本时由这些真二进制测试重新核对。

**Gemini / Qwen 权限往返的真二进制事实**（gemini 0.71.1、qwen 0.28.6，`tests/toolkits/acp/runtime/acp/test_real_acp_permission_round_trip.py`；真实二进制由本机脚本化的假模型 API 驱动——Qwen 走 OpenAI chat.completions，Gemini 走 `streamGenerateContent`——隔离的 HOME、假密钥，不登录、不调用真实模型；Agent 以存下的 `type: cli` 注册，由契约放到 ACP 上）：

- 每个场景 Gemini 与 Qwen 各跑一次，18 个测试共 36 秒：拒绝 → 文件没有写出，Agent 把取消报给模型，回合正常结束；批准 → 新建的文件写出，已有文件先读后改（Qwen 的 `edit`、Gemini 的 `replace`）也写出；`allow_all` → 不问任何人；`safe` 且没人可问 → 写不出；shell 命令以 `execute` 询问，批准才执行；读文件不询问。
- 两个 Agent 的请求形状不同，宿主界面不能假定同形：Gemini 的 `kind` 是 `edit`、`input` 是空对象、标题是缩略的、`paths` 有值（macOS 上是解析后的 `/private/var/...`）；Qwen 的 `input` 带 `file_path` 与 `content`。
- 宿主宣告过读能力时，Gemini 创建新文件失败，权限请求根本没有发出，工具以「Error checking existing file: Resource not found」结束：Gemini 的 `AcpFileSystemService` 只把 `Error` 实例当作文件不存在，ACP 的 JS SDK 却用普通的 JSON-RPC 错误对象拒绝，宿主回答「资源不存在」于是被当作真正的失败。两种改法都验证过能建出文件：读不到时回空内容，或不宣告读能力；选了后者，因为空内容等于告诉 Agent 文件存在。
- 停止：Gemini 在等宿主回答一条权限请求时，只收到 `session/cancel` 并不结束提示——宿主没有回答，回合在取消 60 秒后仍未结束；宿主按 ACP 对取消的要求把等待中的请求答为 `cancelled` 之后，Gemini 2.3～2.6 秒结束，`DONE` 的 `stop_reason` 是 `cancelled`，文件没有写出，人那边的等待被撤回。Qwen 收到 `session/cancel` 就结束提示（宿主不回答也一样，去掉这个回答后 Qwen 的停止测试仍通过，Gemini 的不通过），回答之后 1.5 秒结束。
- 宿主这一侧的写入失败（磁盘上的目标只读，宿主回 `-32603 Internal error`，`data.reason` 带英文原因；`test_a_write_the_host_cannot_make_is_reported_as_a_failure_and_the_turn_ends`）：Gemini 0.71.1、Qwen 0.28.6、0.29.1、0.29.2 都只发一次写回调，不重试，不改走自己的写盘路径（文件原样），把它记成失败的工具结果，回合照常结束。错误到了 Agent，交给模型的话却不含 `data.reason`：Gemini 是 `Error writing to file: [object Object]`（同上，普通错误对象被当成字符串），Qwen 是 `Error writing to file: Internal error (cause: -32603: Internal error)`。写工作区外的路径：Gemini 自己先拒绝（`Path not in workspace`，没有权限请求也没有写回调）；Qwen 先问宿主、再发回调，宿主回 `-32602 Invalid params`（WARNING `acp_file_write_outside_workspace`），模型收到 `Error writing to file: Invalid params (cause: -32602: Invalid params)`。Qwen 0.28.6 在最后一段文字之后有一步整理记忆，经 `fs/write_text_file` 写它自己的记忆目录（在工作区外，被这样拒绝），`done` 不等它：假模型即时回答时，被拒的一次在最后一段文字后 2.0 s 收到 `done`（没有记忆写入的对照 3.7 s）；假模型每个请求慢 4 s 时，记忆步骤的请求还在等模型，`done` 已在 0.2–0.8 s 后到。0.29.1 与 0.29.2 的记忆步骤自己写盘，不再回调宿主。

**Gemini / Qwen 会话续接的真二进制事实**（gemini 0.71.1、qwen 0.28.6，`tests/toolkits/acp/runtime/acp/test_real_acp_session_continuity.py`；同样由脚本化的假模型 API 驱动，证据是 Agent 发给模型的请求里还有上一个回合说过的话）：

- 握手声明各不相同：Gemini 只有 `loadSession`（没有 `sessionCapabilities`，对 `session/resume` 回「method not found」），Qwen 有 `loadSession` 与 `sessionCapabilities.list` / `resume`，opencode 另有 `fork` / `delete` / `additionalDirectories` / `close`（opencode 2.3.2 把目录原样随会话存放、`session/list` 原样列出，`session/resume` 带新列表时整个替换旧列表）。运行时只调用 Agent 声明过的方法，声明记在 `AgentCapabilities`，能力与使用它的代码一起进入。
- 续接：Qwen 经 `session/resume`，响应前没有历史重放；Gemini 经 `session/load`，响应前把整段历史（用户与 Agent 的消息）作为 `session/update` 重放。重放在 `begin_turn` 时被丢掉，回合输出里没有上一个回合的回复；新进程续接后发给模型的请求带着上一个回合的内容。
- 失效：Gemini 对不认识的会话回 -32603「Invalid session identifier」，Qwen 回 -32002；除 `auth_required`（-32000，登录问题，记录保留）外，宿主一律按「Agent 不认识这个会话」处理：开新会话、发出 `session_expired`、记录被新会话替换。记录的账号与本运行时不符时不问 Agent，直接按此处理（见「命名账号」）。
- 一个运行时对每个 harness 会话持有一个 ACP 会话；事件带的是宿主的会话 id，不是 Agent 的。Qwen 另会发出不是 ACP 方法名的厂商通知（`qwen/notify/…`），SDK 把它们记成 ERROR 日志（Method not found），不影响回合。
- `fork`、`list` 已在握手里读到，但没有使用它们的功能前不进 `AgentCapabilities`：分叉随会话/任务的 worktree 与 /fork。`additionalDirectories` 已进 `AgentCapabilities.additional_directories`，由会话的额外目录使用；契约标了 `roots_at_create_only` 的 agent（Kimi Code）不记录它（见 §6「额外目录」）。

### 3.6 BackendDetector（后端自动检测）

**检测策略**：
1. `which` / `where` 命令
2. 扩展 PATH 搜索
3. 常见安装路径（/usr/local/bin, ~/.local/bin）；用户无权读的目录按没有处理、接着找下一处（`os.path.isfile`；`Path.is_file` 对拒绝会抛 `PermissionError`，一个读不了的 `~/.local/bin` 会让所有 CLI 的检测一起失败）
4. npm global
5. 可选版本检测（`--version`，按调用方需要开启）
6. 可选强制刷新（`refresh=True`，绕过缓存）

**返回**：`list[DetectedBackend]`（name, path, version）
**缓存**：进程级双缓存（带版本 / 不带版本）+ 软 TTL（默认 300s），避免重复路径扫描与重复版本探测，同时避免长期陈旧结果常驻

### 3.7 RuntimePool

**价值**：统一管理任意 `RuntimeBackend` 实例，配置驱动 + 并发控制（`asyncio.Semaphore`）。

```
RuntimePool(*, max_concurrent: int = 4, cli_session_store: CliSessionStore | None = None)
├── register(name, config: RuntimeConfig) -> None
├── get(name, workspace) -> RuntimeBackend  # 按（名字, 工作区）惰性创建的共享后端
├── prompt(name, task, *, workspace, mode) -> str   # 委托 run_turn()，收集 text_delta
├── run_turn(name, prompt, session_id, *, workspace, mode, mcp_servers, images, permissions) -> AsyncGenerator[RuntimeEvent]  # Semaphore 并发控制
├── cancel(name, session_id) -> None        # 级联取消 → 正在跑该会话回合的后端的 backend.cancel()；没有在跑的回合时什么也不做
├── available_backends -> list[str]
├── release_resident() -> None              # 只释放常驻进程型（ACP、app server）后端，保留 CLI 后端及其 --resume 状态
└── close_all() -> None                     # 关闭所有后端（含在途 oneshot）
```

**要点**：
- `RuntimeConfig.backend_type` 选择 `AcpRuntime` / `CliRuntime` / `CodexRuntime`
- `max_concurrent` 限制同时执行的委托任务数，避免进程与文件句柄耗尽
- `prompt()` 委托给 `run_turn()`，并发控制统一在 `run_turn()` 层
- **回合的工作区 `workspace`**：调用方给每个回合一个启动目录（绝对路径，由 `types.normalize_workspace` 规整，相对路径当场 `ValueError`）；池、运行时与委派工具都不从进程目录或环境推断它，也不把它写进提示词。后端按 `(名字, 工作区)` 创建，并在整个生命周期内固定在该目录：同一个 agent 在两个目录里各有自己的后端、会话与进程，互不串用。`RuntimeConfig` 描述 agent 是谁，不带目录
- **会话模式 `mode`**：`persistent`（默认）每个（后端名, 工作区）共享一个后端实例，会话跨回合延续（CLI 的 `--resume` id、ACP 的常驻进程与会话）；`oneshot` 在**私有后端实例**上运行、回合结束即关闭（关闭失败只记 warning，不覆盖回合结果或回合异常）——总是全新会话，且不触碰 persistent 后端的会话与进程。在跑的回合按 `(name, session_id)` 登记，`cancel` 只作用于登记里的回合（还在等后端的回合没有可停的东西，什么也不做），`close_all` 把登记里的私有后端一并关闭；同一（名字, 工作区）的回合由 per-backend 锁串行化（避免同一工作区同时跑两个同名 agent）
- **空闲释放 `release_resident()`**：宿主在会话空闲时调用，只关闭并摘除常驻进程型（`backend_type` 为 `acp` 或 `app_server`）后端，下一回合惰性重建（Codex 的对话在有 `cli_session_store` 时从它的 rollout 续接）；CLI 后端回合之间没有进程，只持有 `--resume` 会话 id，原样保留，所以空闲回收不会让 CLI 会话断档。调用方须保证此刻池上没有在跑的回合（与 `close_all()` 同一约定）
- **CLI 会话持久化 `cli_session_store`**：宿主可注入 `CliSessionStore`（`load` / `save`，键为 harness session id，一个 store 服务一个会话作用域），让 CLI 后端的 `--resume` id 与 Codex 的线程 id 跨宿主进程重启存活。只注入共享的 persistent 后端；oneshot 私有后端是回合结束即消失的全新会话，既不读也不写 store。store 的任何异常只记 warning 并降级（丢连续性，不丢回合）；harness 在回合收尾处直接 await store 且不设超时，调用时延由实现方自己约束；harness 本身不依赖任何存储实现
- **进程生命周期**：不做周期性存活巡检。`CliRuntime` 每回合一个进程，回合之间没有进程是正常空闲态；`AcpRuntime` 与 `CodexRuntime` 的常驻进程退出后，下一次 `run_turn` 发现 `is_alive` 为假就重新拉起进程（`_ensure_connection`）。`AcpRuntime` 的 `is_alive` 在进程的输出流结束时就为假，不等事件循环报出退出码（`CodexRuntime` 的连接同样看对端是否已关闭）：SDK 在输出流结束时关闭连接，这件事与退出码谁先被看到因平台而异，在 `windows-latest` 上实测，进程被杀 0.01 s 后发起的下一回合若只看退出码，会拿到已关闭的连接并再次以「Connection closed」失败。进程是否卡住不属于存活检测，由 `timeout_seconds` 兜底；各回合静默期间 `CliRuntime`、`AcpRuntime` 与 `CodexRuntime` 每 15 s 发一个 `working` 状态（见 §6 “静默心跳”），宿主的空闲看门狗据此知道它还活着
- **委托窄协议 `DelegationPool`（`types.py`）**：委托调用方只依赖 `available_backends` / `get_config` / `run_turn`（必带 `workspace`）/ `cancel`；`RuntimePool` 与宿主侧包装器（如按会话登记在途回合的 facade）都满足它，`create_invoke_acp_agent_tool` 接受它
- **权限 `permissions`**：`run_turn(permissions=broker)` 把一个 `PermissionBroker` 交给本回合，由 `TurnPermissions` 包好后传给后端；只有声明 `supports_permission_requests` 的后端会问它，其余后端与没有 broker 的回合里，`safe` 的 Agent 只能读取
- **MCP 注入能力守卫**：`run_turn()` 在转发 `mcp_servers` 前检查 `backend.capabilities.supports_mcp`，不支持的 backends（如 `CliRuntime`）收到 `None` 而非原始配置，杜绝向不支持 MCP 注入的后端传递配置引发会话崩溃；跳过时记录 `pool_mcp_skipped` WARNING 便于观测，回合以一条 `mcp_not_attached` status_update（`servers`：未交出的 Server 名）开头，宿主据此如实告诉用户 agent 没有拿到这些 Server，而不是把缺了它们的回答当成有它们的回答；只有名为 `MEMORY_SERVER_NAME`（`mcp_servers.py`）的记忆服务器未交出时，委派步骤才说「没有交出记忆」，其他 Server 只显示为普通状态行
- **图片能力守卫**：`run_turn(images=[本地图片文件…])` 与 MCP 同形——只有声明 `supports_images` 的后端才收到文件列表，其余收到 `None`（记 `pool_images_skipped` INFO，不是告警：宿主提示词里仍有图片路径一行作为兜底；回合以一条 `images_not_sent` status_update 开头，让宿主能如实告诉用户这张图没有直接交给 agent）；直接调用 `CliRuntime` 传入它不接收的图片会记 `cli_runtime_images_ignored` WARNING；`AcpRuntime` 面对没有声明图片提示能力的 agent，只发文本块并记 `acp_runtime_images_skipped` INFO，回合以同一条 `images_not_sent` status_update 开头
- **额外目录能力守卫**：`run_turn(roots=[绝对目录…])` 先经 `normalize_roots` 规整（每个目录一种写法、去重、去掉与工作目录相同的，相对路径抛 `ValueError`，与工作目录同一条规则），再由池丢掉不存在或不是目录的项（记 `pool_roots_missing` WARNING；全部丢掉时回合与没有额外目录一样，不算「没交给 agent」，不发通知），然后与图片同形：只有声明 `supports_roots` 的后端才收到目录列表，其余收到 `None`（记 `pool_roots_skipped` INFO，回合以一条 `roots_not_attached` status_update 开头）；直接调用 `CliRuntime` 传入它不接收的目录记 `cli_runtime_roots_ignored` WARNING 并发同一条通知。每个回合都要交出完整的目录集合：上一回合交过、这一回合没再交的目录，这一回合就不可达

### 3.8 RuntimeConfig（统一配置）

```
RuntimeConfig (frozen dataclass)
├── backend_type: "acp" | "cli" | "app_server"
├── command: str | None                  # CLI/ACP/app-server 的可执行文件路径
├── args: list[str]                      # 命令行参数
├── env: dict[str, str] | None           # 额外环境变量
├── timeout_seconds: int = 300           # 整个回合的时间上限（含 CLI 静默的时间），由宿主按场景设置
├── permission_mode: PermissionMode      # 权限模式
├── auth_mode: AuthMode = "subscription" # 鉴权模式：订阅登录态 / API Key
├── mcp_servers: Sequence[McpServerConfig] # 交给 agent 的 MCP Server（stdio 或 HTTP）
├── max_response_chars: int = 50_000     # 响应截断限制
├── max_turns: int = 25                  # 轮次上限：有原生上限的 CLI（Claude）经 --max-turns 自行停止，其余后端由 delegate 按工具调用数兜底
├── description: str = ""                # Agent 能力描述（注入 tool description）
├── account_home: str | None = None      # 已知 Agent 的 CLI 搬进去的命名账号目录（绝对路径，AccountStore 给出）；None：CLI 自己的默认 home
├── client: ClientIdentity               # 宿主向 Agent 自报的身份（name / title / version），ACP 的 initialize 与 Codex 的握手共用；默认 myrm_agent_harness / Myrm Agent / 本包版本
└── ask_mode: str | None = None          # 契约之外的 ACP 命令：它会先询问宿主的那个会话模式，`safe` 把会话守在这里；None 时这样的命令在 `safe` 下被拒绝（已知 Agent 的模式取自契约，不能再给）
```

**环境变量管理 + 鉴权模式（`auth_mode`）**：
- 环境基线：`build_safe_env()` 只让子进程继承核心变量（PATH、HOME、语言、代理等，复用 `core/security/process_env/env_isolation.py` 的 `CORE` 策略）加上该 CLI 自己的登录目录变量（`CLAUDE_CONFIG_DIR` / `CODEX_HOME` / `GEMINI_CLI_HOME` / `QWEN_HOME`，取自 `DriverSpec.relocation_vars`）；宿主的 provider 密钥与其余环境一律不带——委托 CLI 会把自己的环境原样交给它执行的每条命令。后端另需的变量（`JAVA_HOME`、`SSH_AUTH_SOCK`、云厂商路由变量等）经 `RuntimeConfig.env` 设置。宿主独占的变量（`drivers/host_env.py`）最后写入、覆盖配置里的同名值：Kimi Code 的 `KIMI_CODE_NO_AUTO_UPDATE=1`（不让它自己更新成未经核对的版本），Pi 的 `PI_SKIP_VERSION_CHECK=1`（不让 pi-acp 0.0.36 每次建会话都同步查询 npm 的新版本），以及 OpenCode 的 `OPENCODE_CONFIG_CONTENT`——用户在同一变量里写的其他键保留，宿主的权限配置（逐项询问、禁用子智能体与提问）整体写入其中。`CliRuntime`、`AcpRuntime` 与 `CodexRuntime` 启动前统一调用；「企业网络兼容」打开时它还在末尾补上 `NODE_USE_SYSTEM_CA=1`（`infra/tls_compat.py::with_node_system_ca`），让基于 Node 的 CLI 像宿主一样信任操作系统证书库，`RuntimeConfig.env` 自己写了该变量则保留它的值；受管工具链下载的 Node 是认该变量的 `NODE_VERSION`，其 npm 安装子进程同样带它
- 账号（`RuntimeConfig.account_home`）：宿主把已知 Agent 跑在命名账号的目录里时，`build_safe_env` 在 `RuntimeConfig.env` 之后、宿主独占的变量之前写入把该 CLI 搬进那个目录的变量（`launch_env.account_env`；各 CLI 怎么被搬由 `DriverSpec` 给出）。必须在 `RuntimeConfig.env` 之后写：Gemini、Qwen 的家目录变量（`GEMINI_CLI_HOME`、`QWEN_HOME`）带 provider 前缀，订阅模式会把 `env` 里这类条目当作密钥丢弃，所以只能由这里写入。`account_home` 必须是绝对路径且命令必须是已知 Agent，否则 `RuntimePool.register` 当场抛 `ValueError`，不留到首个回合才失败
- 宿主身份（`RuntimeConfig.client`，`client_identity.py::ClientIdentity`）：宿主在 ACP `initialize` 的 `clientInfo` 与 Codex app-server 握手的 `clientInfo` 里向 Agent 自报的名字、标题与版本，默认是 `myrm_agent_harness`、`Myrm Agent` 与本包版本；嵌入 harness 的宿主在这里报自己，Agent 的日志与 user-agent 里看到的就是它。`name` 只许字母、数字、`.`、`_`、`-` 且以字母或数字开头：Codex 把名字原样放进自己的 `userAgent`（`<名字>/<版本> (…)`），宿主靠名字之后的版本号读出 server 版本，Agent 会改写的字符会让版本读不出来，所以构造 `ClientIdentity` 时就拒绝，不等到握手才发现
- Claude 默认环境：`claude.ENV_DEFAULTS` 垫在宿主与配置环境之下（后两者可覆盖）；Claude 的 `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1` 让无头回合不留后台任务（后台任务期间 `claude -p` 不会退出）
- `subscription`（默认）：剥离所有 provider 密钥 **并丢弃** `env` 中注入的密钥，强制委托 CLI 走自身订阅登录态（用户的 ChatGPT Plus / Claude Max / Gemini 订阅），绝不静默回退按量计费的 API Key
- `api_key`：业务层经 `env` 注入该后端应计费的单一 provider 密钥，剥离基线后重新应用；Codex app server 不从环境读密钥，所以 `CodexRuntime` 用 `account/login/start` 把密钥交给 server（只在内存里），并让 Codex 以 `-c cli_auth_credentials_store="ephemeral"` 启动，密钥不进子进程环境（它会被 Codex 执行的每条命令继承）、不写进 Codex 的 home，用户自己的登录文件原样不动（`test_an_api_key_logs_in_through_the_server_and_leaves_the_users_own_login_alone`）
- 价值：让用户在自己的机器上用已购订阅驱动外部 CLI，无需重复购买 API Key；托管部署不保存订阅登录，只用 API Key（详见 3.10 auth 子系统）

### 3.9 _base.py（RuntimeBackend 基类）

**价值**：提取各 Runtime 的通用逻辑，避免重复代码。

**通用功能**：
- 环境变量清理（`build_safe_env`）
- 超时控制（`asyncio.timeout`）；回合生成器由 `aclosing` 收尾，超时、异常或消费方提前放弃都会停掉外部进程
- 流式响应截断（`max_response_chars`，统一对 TEXT_DELTA 事件逐字符计数）
- 日志规范化

### 3.10 auth 子系统（订阅鉴权）

**价值**：让委托的外部 CLI（Codex / Claude Code / Gemini / Qwen）运行在**用户自己的模型订阅**上而非按量计费的 API Key。框架只出**机制**（业务无关），由业务层驱动登录、状态徽章与登出，并判定当前部署是否允许保留订阅登录。宿主从不持有凭据：登录由 CLI 自己完成并保存，这里没有任何接受凭据再存下来的入口。

```
auth/
├── accounts.py         # AccountStore：同一个 CLI 的多个登录各占一个目录（命名账号 + 按 API Key 计费运行的稳定目录）
├── credential_store.py # CredentialStore：状态检测 / 清除（从不写入凭据）
├── terminal_login.py   # terminal_login：用户在终端里敲的官方登录命令（账号隔离变量、CLI 的路径与托管 Node），按 POSIX / PowerShell / cmd.exe 各写一份，不启动任何进程
└── logout.py           # log_out：先让 CLI 自己登出，再清凭据文件，返回 CLI 事后报告的登录态
```

**机制**：
- **登录态检测**（`resolve_login_state`）：该后端是否已登录？有状态命令的 CLI（`claude auth status`、`codex login status`）问 CLI 自己并以它的回答为准，没有的（gemini、qwen）与 CLI 无回应时退回 `CredentialStore.state` 的文件判断；驱动状态徽章；鉴权态从不缓存（用户随时登录/登出）
- **终端登录**（`terminal_login`，四个 CLI 都是）：`claude auth login --claudeai` 打印链接并向用户要页面上的验证码，`codex login` 起本机回调并打印链接（浏览器与 CLI 不在一台机器时用 `login --device-auth`，即 `remote=True`，`DriverSpec.remote_login_args`），Gemini 与 Qwen 没有登录命令（界面首次启动时才问）；由宿主驱动就得让用户的验证码与登录经过宿主，所以由用户在终端里跑 CLI 自己的登录，宿主只描述这条命令：CLI 按终端会找到它的方式写（终端按名字能找到的就是这个文件时写名字，否则写路径，由隔离工具链装的 CLI 同时把托管的 Node 放到 `PATH` 前面）、把登录留在账号目录里的变量（`isolated_env`），按 POSIX、PowerShell、cmd.exe 各写一份（cmd.exe 写不出的路径，该写法不给）；之后再问 CLI 自己谁登录了
- **登出**（`log_out`）：删凭据文件够不着放在钥匙串里的登录，所以先让 CLI 自己登出（`claude auth logout`、`codex logout`，带该 home 的环境、不带运营方的 provider 密钥），再清文件，最后返回 CLI 事后自报的登录态；真二进制契约（`test_real_cli_login_flow.py`）盯住各登录命令（含用户在终端里敲的那条）仍被 CLI 接受、各 CLI 自己的登出让 home 不再有登录
- **命名账号**（`AccountStore`）：同一个 CLI 的两个订阅登录（工作号、个人号）不能共用 CLI 存登录的那个目录。账号就是宿主在自选根目录下按名字建的目录 `<根>/<后端>/<名字>`，目录树本身是登记表（不存第二份记录，也不跟随符号链接）；CLI 被重定向进去后只看得到该账号的登录、设置与历史，用户自己 home 里的登录不被碰。各 CLI 的搬法是它契约的一部分（`DriverSpec.isolated_env`）：Claude `CLAUDE_CONFIG_DIR`、Codex `CODEX_HOME`、Qwen `QWEN_HOME`、Gemini `GEMINI_CLI_HOME`（状态在 `<根>/.gemini` 下）并加 `GEMINI_FORCE_FILE_STORAGE=true`（否则 Gemini 把凭据放进所有 home 共用的系统钥匙串，账号会悄悄共用一个登录）。`AccountStore.api_key_home` 给按 API Key 计费的运行一个从不被登录、不是账号、不被列出的稳定目录，遗留的订阅登录因此不会被读到。会话与账号的绑定随会话记录保存：ACP 会话记录的 `account` 写下创建它的账号目录（规范化后的绝对路径；默认账号即该 CLI 在默认 home 下的目录，由 `DriverSpec.resolve_home` 按启动环境算出）。续接时记录的账号与本运行时不符，不问 Agent，走既有的“会话失效”重试开新会话并提示。记录未写账号的（CLI 自己的记录，或导入写下的）照常续接；桥接 Agent（`DriverSpec.bridge_state`，即 Pi：它的会话索引由所有账号共享，id 无法说明归属）则不续接，同样开新会话。真二进制契约（`test_real_cli_account_home.py`）逐个 CLI 盯住：作为账号跑一回合，写下的一切都在账号目录里（进程自己的 home 里不出现任何 CLI 的家目录，即 `_CLI_HOMES` 列出的那些；桥接自己的状态 `.pi/pi-acp` 不在其列）、对话只在该账号里续接、一个账号里的登录只是该账号的登录
- **不接受凭据**：`CredentialStore` 只检测与清除，没有写入口；订阅登录由 CLI 自己落盘，harness 无法拦截，业务层必须在不属于用户的宿主（托管沙箱）上于描述终端登录、打开登录终端之前拒绝，检测与清除照常可用，使留下的登录仍能被看到并移除
- **厂商条款**：订阅登录与 API Key 受各 Agent 厂商自己的商业条款约束（含是否允许被第三方应用驱动）；harness 不替任何使用者取得授权。面向多用户托管的宿主，使用者须自备所用 Agent 的厂商条款（自己的订阅或 API Key），哪些 Agent 可以注册与运行由宿主在自己这一层决定
- **Claude Code 的订阅只由它自己的 CLI 驱动**：已知 Agent `claude` 的通道由契约定为 `cli`，harness 自己不经 Agent SDK，也不经第三方 ACP 适配器（`claude-agent-acp`）去驱动它的订阅。依据是厂商条款（2026-11 读到，此后没有重读）：基于 Agent SDK 的产品须用 API Key，托管须商业条款；条款会变，要重议先重读原文。上文运行时表里的「ACP 桥接器」只说明 `AcpRuntime` 能驱动什么，不是 harness 为 Claude 订阅开的路；用户自己配置的适配器命令是用户自己的选择，按上一条由用户自备条款

**设计铁律**：
- 鉴权态**绝不进入** Turn1 工具描述；`create_invoke_acp_agent_tool` 使用**固定 schema**（backend 列表仅在运行时 KeyError 返回值中暴露），不破坏提示词前缀缓存
- 凭据路径环境感知：宿主通过重定向 home（如 `CODEX_HOME` → 持久卷）即可持久化凭据，harness 不依赖部署形态
- **不读部署模式**：ACP 工具包既不读取也不命名部署形态（`DEPLOY_MODE`、`deploy_mode`），同一份库在本机、桌面与托管沙箱里行为一致；是否允许某个 Agent 在某个部署上安装或运行由宿主在注册之前决定，独立使用 harness 的人因此没有看不见的模式开关（`tests/architecture/test_acp_names_no_deployment_mode.py` 守着这条线）
- 登录态以 CLI 自述为准（文件判断看不见 macOS Keychain 里的 Claude 登录，也会把 CLI 已不认的文件当作已登录），但仍**不做运行时硬预检**：CLI 自身的未登录错误以 `AUTH_FAILED`（Claude 的 `authentication_failed`、Codex 的 401）带着 CLI 原话准确透传，状态可见性由徽章承担。两个 CLI 的自述格式由真二进制契约测试（`test_real_cli_login_contract.py`）盯住：claude 在 stdout 打 JSON（`loggedIn`、`authMethod`，未登录时退出码为 1），codex 在 stderr 说话（退出码 0 / 1）

---

## 4. 文件结构（与代码库一致）

```
acp/
├── __init__.py             # 惰性导出 RuntimePool / RuntimeConfig / RuntimeBackend
├── acp_agent_tools.py      # delegate 工具门面（业务层委托入口）
├── delegate_report.py      # 一次委托回合的报告：用量与计数、只带标题的通知步骤、Agent 提前结束时给调用模型的注记
├── client_identity.py      # ClientIdentity：宿主向 Agent 自报的名字、标题与版本（ACP 与 Codex 两种握手共用）
├── context_brief.py        # 上下文接力：BriefTurn / HistoryProvider 与 brief_prompt（渲染有界、脱敏、带随机标记的对话记录，只给从头开始的会话）
├── mcp_servers.py          # 宿主交给 agent 的 MCP Server：StdioMcpServer、HttpMcpServer（名称与 URL 校验，env / headers 不进 repr），read_only 声明只读
├── types.py                # RuntimeEvent、Protocol（含 CliSessionStore）、RuntimeConfig、CliSessionRecord、错误码等
├── ACP_SYSTEM.md           # 本设计文档
├── _ARCH.md                # 模块索引
├── core/                   # 共享基础设施
│   ├── __init__.py
│   ├── probe.py            # run_probe：向 CLI 提一个短问题（--version、auth status），精确环境、输出与时间有界，超时杀整棵进程树
│   └── backend_detector.py # CLI 探测（detect + detect_with_auth 安装+登录态一次性视图；版本与登录态并发询问）
├── drivers/                # 已知 Agent 的契约（业务无关）
│   ├── __init__.py         # 公共导出
│   ├── spec.py             # DriverSpec / PermissionFlags / AcpAdapter：一个 Agent 的契约长什么样（叫什么、npm 包、凭据路径、登录/登出/查询登录态的命令、谁来跑登录、通道与启动参数、会询问宿主的证明（会话模式，或声明没有）与适配器、权限旗标与各模式参数、家目录重定位变量）；自相矛盾的契约构造不出来
│   ├── registry.py         # 已知 Agent 的登记（每个 Agent 一条 DriverSpec）与按名字/可执行文件（Agent 自己的或它适配器的）查找；同名、同默认名、默认名被另一后端认走、适配器可执行文件撞了别人的名字在 import 时就报错
│   └── launch.py           # resolve_cli_args / resolve_acp_args（给出启动的可执行文件与参数）/ resolve_app_server_args：每种通道一个启动参数解析器
├── auth/                   # 订阅鉴权子系统（业务无关机制）
│   ├── __init__.py         # 公共导出
│   ├── accounts.py         # AccountStore：命名账号（每个登录一个目录）与按 API Key 计费运行的稳定目录
│   ├── credential_store.py # 状态检测 + 清除
│   ├── launch_env.py       # cli_base_env：每次启动 CLI 的基线环境（回合与探测共用）；account_env：把 CLI 搬进账号目录的变量
│   ├── login_state.py      # probe_login / resolve_login_state：CLI 自述的登录态，文件判断作兜底
│   └── terminal_login.py   # terminal_login：用户在终端里敲的登录命令，三种 shell 的写法
├── runtime/                # Runtime 方向（Agent → 外部 Agent）
│   ├── __init__.py
│   ├── _base.py            # BaseRuntime、build_safe_env、各运行时共用的静默心跳（KEEPALIVE_SECONDS / working_status）与连续 401 重试上限 UNAUTHORIZED_RETRIES_LIMIT
│   ├── event_text.py       # 各运行时共用的文本：工具调用摘要、失败文本整理 condense_failure_text、消息之间的段落分隔 paragraph_break
│   ├── process.py          # ManagedProcess / spawn_managed_process：逐行 stdout（静默满一个周期产出 None 供心跳）、有界 stderr 尾部、唯一的停止入口（SIGTERM → SIGKILL，连同脱离进程组的后代）；程序不存在抛 ProcessLaunchError，batch 文件带不了参数抛 UnsafeLaunchError
│   ├── process_session.py  # session_left_by / start_stamp_of：已退出的 Agent 领头的会话里仍在的进程（崩溃、一次性回合结束后留下的后台程序，含 Codex 单开进程组的 MCP Server，以及停止的宽限期里才起的进程），按 spawn 时读到的启动时间戳认出被别的进程占了的 pid
│   ├── orphans.py          # HOST_ENV / host_marker / reap_orphaned_agents：每个 Agent 带着启动它的宿主的标记，宿主被强杀后下一个宿主启动时按标记结束它们（及其后台程序）
│   ├── windows_launch.py   # resolve_launch：配置的命令到 CreateProcess 之间的唯一一步，三个运行时共用；Windows 上按 PATH × PATHEXT 找到文件，npm shim 按它跑的 node 与脚本直接启动，其余 batch 文件只带 cmd.exe 不当语法读的参数
│   ├── session_book.py     # 会话记录簿 CliSessionBook（Claude 会话 id、Codex 线程 id、ACP 会话 id；内存优先 + 写穿到宿主 CliSessionStore）
│   ├── image_blocks.py     # 回合图片文件 → base64 块（ImageBlock）：按文件头判定格式，读不了或不是图片的略去并记 WARNING；各运行时共用
│   ├── pool.py             # RuntimePool
│   ├── stop_signal.py      # StopSignal / stopped_error：停止做成可等待的事件，回合建立之前的等待与它竞速，停止到达时立即结束（ACP 与 Codex 共用）
│   ├── turn_permissions.py # TurnPermissions：回合内的权限请求守卫（broker 出错按拒绝、点名的文件在询问期间换了地方则收回允许、等人时暂停时间上限、回合结束撤销等待）
│   ├── acp/                # ACP 后端子包（逐文件说明见 runtime/acp/_ARCH.md）
│   │   ├── __init__.py
│   │   ├── runtime.py      # AcpRuntime：ACP 子进程 + JSON-RPC（静默心跳；ACP SDK 缺失 → BACKEND_NOT_FOUND）
│   │   ├── capabilities.py # AgentCapabilities：Agent 在 initialize 里声明的能力（图片、HTTP MCP、load、resume、close），运行时只按它决定调用什么
│   │   ├── sessions.py     # AgentSessions：harness 会话对应的 ACP 会话、续接（resume 优先于 load）、失效与工作目录变化；OpenedSession.fresh 标出刚新建的会话
│   │   ├── ask_mode.py     # SessionReport / hold_to_ask_mode：Agent 报告的会话模式（`modes` 或 mode 选项），`safe` 下把会话守在会询问的那个模式或拒绝（要求的模式由 `expected_ask_mode` 给出）；`ask_proof_refusal` 只凭契约就拒绝没有询问证明的 Agent
│   │   ├── prompting.py    # run_prompt / consume_events / settle_prompt：发出 session/prompt，把回调处理器的事件按静默心跳取出，回合结束时收尾提示
│   │   ├── callback.py     # ACP 回调处理器（会话更新、工作区内按字节读写的文件回调；权限请求交给 permission_policy）
│   │   ├── mcp_origin.py   # mcp_server_of：agent 在权限请求的 _meta 里说一次工具调用属于宿主交给它的哪个 MCP Server
│   │   ├── permission_policy.py # AcpPermissionPolicy：`safe` 下放行读类动作与宿主声明只读的 MCP Server 的工具、其余交给 broker，记住人同意过的文件；本回合放行的调用号记在 `_approved_calls` 里，供事后监视核对（`unapproved_write`）
│   │   ├── tool_calls.py   # ToolCallLedger：本回合每个工具调用的最新快照（按调用号合并增量，有界，最旧的先丢）；权限请求的内容由它补全
│   │   ├── preflight.py    # 预检：真实握手并建一个临时会话、核对询问模式，结论以 `PreflightOutcome` 给出，收尾时删除或关闭会话（不发提示词）
│   │   └── stalled_agent.py # 对不再读 stdin 的 agent 有界停止：5 s 后结束 agent 及它启动的全部进程
│   ├── codex/              # Codex app-server 后端子包
│   │   ├── __init__.py
│   │   ├── runtime.py      # CodexRuntime：常驻 server、线程与回合、停止与失败收尾、静默心跳、401 快速失败
│   │   ├── connection.py   # 一个已启动并握过手的 server 进程（环境、握手与版本下限检查、API 密钥的内存登录、停止）
│   │   ├── rpc.py          # JSON-RPC 对端：请求、通知与 server 发来的请求（请求参数从不进日志）
│   │   ├── protocol.py     # 宿主说的话：握手、版本下限、回合策略（权限模式 → 审批策略与沙箱）、开线程（含必须起得来的宿主 MCP Server）与跑回合的请求
│   │   ├── turn_events.py  # 一个回合的通知 → RuntimeEvent（纯翻译，无 I/O）
│   │   ├── approvals.py    # server 的审批请求 → PermissionRequest → 答复
│   │   ├── threads.py      # 线程簿：会话对应的线程、续接、失效与工作目录变化
│   │   ├── stopping.py     # 回合建立之后的停止：turn/interrupt，并等回合结束（回合建立之前的四次等待由 stop_signal.StopSignal 在停止到达时立即结束）
│   │   ├── items.py        # 回合内已见的条目（补丁内容供审批与事件共用）
│   │   ├── usage.py        # 线程累计用量 → 每步增量
│   │   ├── failure.py      # 由结构化 codexErrorInfo 归类失败
│   │   └── wire.py         # 对 server 发来的 JSON 的类型化读取
│   └── cli/                # CLI 后端子包
│       ├── __init__.py
│       ├── claude.py       # Claude Code 的命令行（续接语法、原生轮次上限、增量文本、图片传递（with_stream_input / image_message）、宿主 MCP Server 的配置文件、权限桥、默认环境变量）与会话 id 形态校验；is_claude 按程序名认出它
│       ├── attempt.py      # TurnInput（提示词、图片、历史来源）与 Attempt（一次进程运行的记录：是否失效续接、回合收尾事件）
│       ├── failure.py      # 失败分类：用 CLI 自己的话（result 行 / 退出码）给出错误码
│       ├── parser.py       # 各输出格式共享的事件构造（工具调用/结果、usage、thinking）与 error 行的原文 error_text
│       ├── permission_bridge.py # PermissionBridge：Claude 权限询问的本机回环 MCP 端点（每回合一个，随机 token）
│       ├── runtime.py      # CliRuntime：启动、续接、失效重试、会话 id 落盘、静默心跳、401 快速失败、回合收尾
│       └── turn_parser.py  # 单回合 NDJSON 解析器（announce / result / 顶层 error 通知 / 连续 401 重试计数 / 增量文本去重）
└── toolchains/             # 隔离工具链（Node/npm）
    ├── __init__.py
    └── manager.py          # IsolatedToolchainManager：安装要么产出能启动的 CLI 要么抛 ToolchainError；内核锁、有界下载与 npm、跟随用户 npm 配置；toolchain_base_dir() 给出安装目录（MYRM_TOOLCHAIN_DIR，每次调用时读取）
```

`toolkits/acp/acp_agent_tools.py` 通过 `RuntimePool` 发起委托，汇总 `USAGE_UPDATE` 事件的 token 消耗并推送至前端；用户停止时经 `utils/runtime/cancel_hook.on_token_cancelled` 停掉外部进程。`runtime/cli/turn_parser.py` 把一个回合的 NDJSON 行解析为 `RuntimeEvent`：Claude stream-json（content block 里的文本与 tool_use / tool_result，`--include-partial-messages` 的 `stream_event` 增量文本并按 API message id 去重）、一行一个事件的通用格式与纯文本；同时暴露 CLI 最先 announce 的会话 id 与 CLI 自己的 `result` 结论。`runtime/cli/parser.py` 提供各格式共用的事件构造。Codex 不经这条路：`runtime/codex/turn_events.TurnTranslator` 把 app server 的通知（`item/started`、`item/completed`、`item/agentMessage/delta`、`thread/tokenUsage/updated`、`turn/completed` 等）翻成同一套 `RuntimeEvent`，只翻译当前回合的通知；一条新消息接在前文之后时以空行隔开，已经流式发出的条目完成时不重复。

---

## 5. 能力清单

| 能力 | 实现 |
|------|------|
| 可插拔后端 | `RuntimeBackend` Protocol：ACP 与 CLI 两种实现，带 `cancel()` / `resume()` / `get_info()`（§3.1） |
| 权限管理 | 2 种模式：`safe`（能问的 Agent 逐条问人，不能问的只读）/ `allow_all`（§3.5），宿主经 `PermissionBroker` 回答（§3.4） |
| 会话 | `persistent` / `oneshot` 两种会话模式；CLI 的 `--resume` id 可经 `CliSessionStore` 跨宿主进程重启保留（§3.7） |
| 后端检测 | 路径检测 + 可选版本检测，进程级缓存（§3.6） |
| 事件类型 | 8 种（含 `status_update`）（§3.2） |
| 错误处理 | 结构化错误码 + `retryable`（§3.3） |
| 安全模型 | 环境清理、白名单、工作目录内 FS 回调 |
| MCP 集成 | Session MCP 注入，受 `supports_mcp` 能力守卫约束（§3.7） |
| 可复现基准与自测 | `benchmarks/bench_delegation.py`：脚本 ACP Agent 上冷启动、热回合与审批往返的计时，加五项可靠性自测（§9） |

---

## 6. 框架层/业务层边界

> 遵循 FRAMEWORK_DESIGN_PRINCIPLES.md：框架提供 Protocol + 默认实现，业务层按需替换。

### 框架层提供（开箱即用）

| 模块 | 类型 | 说明 |
|------|------|------|
| types.py | 核心类型 | Protocol / dataclass / StrEnum 定义 |
| runtime/_base.py | 基类 | 环境清理、超时、截断 = 自我保护 |
| runtime/acp/runtime.py | 实现 | ACP 协议后端 |
| runtime/cli/runtime.py | 实现 | CLI spawn 后端 |
| runtime/pool.py | 管理器 | 单实例内多后端管理 |
| runtime/turn_permissions.py | 守卫 | 回合内的权限请求：broker 出错按拒绝、点名的文件在询问期间换了地方则收回允许、等人时暂停时间上限、回合结束撤销等待 |
| runtime/acp/permission_policy.py | 实现 | ACP 后端 `safe` 的裁决：读类放行、其余交给 broker |
| runtime/acp/tool_calls.py | 实现 | 工具调用的快照账本：权限请求据此补全内容，事后监视据此核对写类调用是否经过批准 |
| runtime/acp/preflight.py | 实现 | 预检：真实握手并建一个临时会话（不发提示词），给出可跑回合与否的结论码 |
| runtime/acp/ask_mode.py | 守卫 | ACP 后端 `safe` 的根基：Agent 报告的会话模式必须是会询问的那个，否则改回或拒绝这个会话；契约声明没有询问证明的 Agent 在启动前就被拒绝 |
| runtime/cli/permission_bridge.py | 实现 | Claude CLI 的权限询问端点 |
| core/backend_detector.py | 工具 | 后端自动检测 |
| client_identity.py | 配置 | `ClientIdentity`：宿主向 Agent 自报的身份，`RuntimeConfig.client` 经 ACP 与 Codex 两种握手交给 Agent |
| api/delegation.py | 公开面 | 独立使用 harness 的宿主只经 `myrm_agent_harness.api.delegation` 导入：运行池、配置、事件、权限、会话存储、MCP Server 与委派工具；订阅登录、凭据状态、CLI 安装与入站 ACP 服务不在其中 |

### 业务层自定义（通过 Protocol 注入）

| 能力 | 框架提供的扩展点 | 业务层实现示例 |
|------|----------------|-------------|
| 权限交互 UI | `PermissionBroker` Protocol（`run_turn(permissions=…)`） | `decide(request)` 里把请求展示给人，返回 `PermissionVerdict`（myrm-agent-server 的 `ChatPermissionBroker`：每条请求是该聊天里的一条 `external_agent_permission` 审批；人批准时可顺带选「始终允许」，由该聊天 broker 自己的常驻规则先于询问回答，权限模式仍只有 `safe` 与 `allow_all`，harness 不感知规则） |
| 监控集成 | `run_turn` 的事件流 | 逐事件消费并推送到 Prometheus / DataDog |
| 自定义后端 | RuntimeBackend Protocol | HTTP API Agent / 自研 Agent |
| 宿主身份 | `RuntimeConfig.client`（`ClientIdentity`） | 嵌入 harness 的产品在这里报自己的名字与版本，Agent 的日志与 user-agent 里看到的是它而不是 harness |
| 工具链目录 | 环境变量 `MYRM_TOOLCHAIN_DIR` | 把 CLI 与其专用 Node 装进宿主自己的目录；安装、探测与启动环境每次调用时读取，始终指向同一处 |

### 业务层接入（myrm-agent-server）

三层架构将框架能力接入到实际产品：

1. **配置层**：`UserConfig` 表 `config_key='externalAgents'`，JSON 格式 `{"agents": [{name, type, command, args, enabled, ...}]}`
2. **注入层**：`GeneralAgent._setup_external_agents()` 从配置创建 `RuntimePool` + `invoke_acp_agent_tool` 工具
3. **执行层**：LLM 自主决定是否使用 `invoke_acp_agent_tool` 委托任务给外部 Agent

**增强功能**：
- **本地模式自动发现**：本地部署时自动探测 claude/codex/gemini/qwen，每个都带它的契约规定的通道（`type`）
- **配置校验**：无效配置跳过并记录日志，不阻断 Agent 启动
- **权限配置**：每个外部 Agent 可独立配置 `permissionMode`（`safe` 或 `allow_all`）；`safe` 下 Agent 的每次改动都是该聊天里的一条 `external_agent_permission` 审批（WebUI 抽屉、IM 卡片与 REST、批量、过期清理走同一个汇合点），600 秒无人答复按拒绝，回合结束或服务重启时遗留的请求被撤回
- **多渠道支持**：Web Chat 和 Channel 路径均支持外部 Agent
- **容错处理**：外部 Agent 配置失败不影响主 Agent 功能
- **前端名称唯一性校验**：保存时检测重复 Agent 名称，防止配置冲突
- **命令可用性测试**（本地模式）：通过 `POST /channels/manage/external-agents/test` 检测命令是否存在并返回版本信息
- **流式事件消费**：`invoke_acp_agent_tool` 通过 `pool.run_turn()` 逐事件消费，实时日志输出工具调用和状态更新，返回结果包含 tool_calls 计数等元数据
- **前端实时进度推送**：通过 ContextVar + `ToolProgressSink` 机制，`invoke_acp_agent_tool` 在执行期间将外部 Agent 的工具调用和状态事件实时推送至前端 SSE 流（复用 `TASKS_STEPS` 事件类型；会话连续性通知是只带标题的已完成步骤，措辞由前端按 `step_key` 本地化）
- **前端预设模板**：新增模式下提供 Claude Code / Codex CLI / Gemini CLI / Qwen Code 一键填充，降低配置门槛；命令恰好是已知 Agent 时，设置页按服务端 `/catalog` 下发的通道只读显示类型，保存时存契约的通道而不是旧值
- **Max Turns 双层安全护栏**：Layer 1 是 CLI 自己的轮次上限——`claude.with_max_turns` 为 Claude 追加 `--max-turns`，到限后 CLI 自行结束并在 `result` 行（`error_max_turns` / `terminal_reason: max_turns`）报告，`CliRuntime` 不把它当故障，回合以 `DONE` 的 `stop_reason=max_turn_requests` 收尾——ACP Agent 自己的回合上限以同一个 `DONE` 到达，工具路径与直连路径都按「已达轮次上限」收尾（见 3.2 的 `StopReason`）；Layer 2 是 delegate 工具对 `TOOL_START` 的计数，只用于没有原生上限的后端（Claude 之外的一切，工具路径里的 `native_limit`），超限时 `pool.cancel()`——Claude 的一个 agent 轮次可发出多个工具调用，对它计数会提前截断。实测（真 claude 2.1.330，脚本化的假 Anthropic API）：`--max-turns 1` 的回合在第一轮工具结果之后以 `result` 行 `subtype: error_max_turns`、`terminal_reason: max_turns` 结束；`max_tokens` 与 `refusal` 两类停止由 Claude 自己重试后以 `is_error: true`、`terminal_reason: api_error` 的 `result` 报告，文字是 CLI 的原话（「API Error: …」），所以它们本来就以 `UNKNOWN` 错误原文呈现，不再另设映射；`tests/toolkits/acp/runtime/cli/test_claude_transcripts.py` 用录制的转录守这些形态，`test_real_claude_turn_end.py` 用真二进制守回合收尾。**回合内文字分段**：Claude 把工具调用前后的文字作为不同消息流出、之间什么都没有，工具调用不内联显示时读成一句连着的话；`TurnParser` 在工具调用之后的第一段文字前补空行（`event_text.paragraph_break` 数已有的换行，回合最开头不补，没有工具调用隔开的两条消息不动；ACP 路径同样用它，见 `acp/callback.py`）
- **稳定 Tool Schema**：`invoke_acp_agent_tool` 使用固定 tool description（不含动态 agent 列表），保护 Turn1 Prompt Cache；`agent_name` 无效时错误响应列出 `available_backends`
- **Deploy 门控（Server）**：`external_cli_deploy.is_external_cli_deploy_supported()` + profile `strip_deploy_incompatible_builtin_tools`；沙箱自动剔除 `external_cli`；BuiltinToolsPanel sandbox 硬禁用 toggle
- **MCP 会话注入**：`RuntimePool.run_turn` → `AcpRuntime.new_session(mcp_servers=…)`，Codex 经 `thread/start` 的 `config.mcp_servers`（无 MCP 时 Server 不传参数（None）；`RuntimeConfig.mcp_servers` 为配置源；注入前经 `capabilities.supports_mcp` 能力守卫，跳过不支持的 backends 并记录 `pool_mcp_skipped`；Server 的类型与各运行时的交付形态见下一条）。一个会话用的 MCP Server 就是打开它的那个回合给的那一份：接上已有对话的新 agent 进程按它自己那个回合给的集合重建（Claude 每回合都是新进程；Codex 的 `thread/resume`、Gemini 与 Qwen 的 `session/resume` / `session/load` 在新进程里都按当前集合，Claude Code 2.1.334、Codex 0.172.0、Gemini 0.71.1、Qwen 0.29.1 上实测），而 agent 进程仍持有的会话不换集合（Gemini、Qwen、Codex 同）：ACP 没有改写活会话 MCP 的请求，`AgentSessions.open` 对持有的会话只比较额外文件夹，Codex 对已载入的线程再发 `thread/resume` 也不换（`test_a_thread_the_server_holds_keeps_the_mcp_servers_it_was_opened_with` 用真二进制钉住）；要换集合的独立宿主新建池，服务端在配置指纹（含记忆随行开关）变化时重建池
- **宿主 MCP Server（类型化 API）**：`mcp_servers.py` 的 `StdioMcpServer`（agent 自己启动的程序）与 `HttpMcpServer`（agent 带 header 以 streamable HTTP 连接的端点）。名称只能是字母数字以单个 `-` / `_` 相连的 1–64 个字符（agent 用它拼出 `mcp__<名称>__<工具>`，名称里不能有 `__`，否则名称在哪里结束就说不清），URL 必须是带主机的 http(s) 地址；`env` 与 `headers` 不进 `repr`，URL 不进错误消息，日志里不泄露凭据。`read_only=True` 表示这个 Server 的工具只读，`safe` 模式下不必逐次询问，如同读文件。各运行时按各自 agent 能接受的形态交付：**ACP**（Gemini、Qwen）经 `session/new` 的 `mcpServers`，HTTP Server 只交给声明了 `mcpCapabilities.http` 的 agent，否则不交，并让**每个回合**以 `mcp_not_attached`（`servers`：未交出的 Server 名）开头；**Claude** 把 Server 写进 `0600`、回合结束即删的 `--mcp-config` 临时文件（凭据不进 argv），`read_only` 的追加 `--allowedTools mcp__<名称>`；**Codex** 写进 `thread/start` 的 `config.mcp_servers`（`{command, args, env}` 或 `{url, http_headers}`，一律带 `required = true`：Codex 默认在后台启动 MCP Server，回合可能抢在它启动完成之前向模型发出请求，模型这一回合就看不到它的工具，启动失败也没有人被告知；`required` 让线程打开时等它，起不来就不开线程，错误带着 Server 名与它自己的原话，真二进制测试用一个起不来的 Server 守着：回合以一条点名该 Server 的错误结束，模型一个请求也没发；起得来却一直不应答握手的 Server 另有限度：不设 `startup_timeout_sec` 时 Codex 等得比宿主等线程的久，宿主先放弃，只说 app server 不再应答，这是可重试的失败，委派工具会再等一次，所以每个条目都带 `startup_timeout_sec`（`protocol.py::MCP_STARTUP_SECONDS`，20 s），由 Codex 自己结束线程并点名该 Server，不可重试；宿主等线程的 `THREAD_OPEN_SECONDS`（`MCP_STARTUP_SECONDS` 的 1.5 倍加 10 s，40 s）要比 Codex 自己的最长等待久（真 Codex 起一个不应答的 `sh -c 'exec sleep 600'`，宿主的等待放宽到 170 s，各 1 次 [实测]：0.172.0 设 5 s 用 5.2 s、设 20 s 用 20.2 s、不设用 31.5 s（Codex 自己的默认是 30 s），都是「required MCP servers failed to initialize: slow: timed out handshaking with MCP server」、不可重试，模型一个请求也没发；0.173.0（发布说明：MCP 连接默认共享）把不应答的 Server 启动两次，设 5 s 用 9.5 s、设 12 s 用 19.4 s、设 20 s 用 30.9 s、不设用 61.0 s，宿主若只等 30 s，设 20 s 时它先放弃；`test_an_mcp_server_of_the_host_that_never_answers_ends_the_turn_naming_it_when_its_startup_wait_is_over` 守着，宿主放弃前 2 s 还没结束就失败）；`read_only` 的加 `default_tools_approval_mode = "approve"`，否则 `on-request` 下 Codex 每次调用前都问）；其余 CLI 与不声明 `supports_mcp` 的后端不交，同样以 `mcp_not_attached` 告知。ACP agent 没有预先批准的机制，所以 `AcpPermissionPolicy` 在 `safe` 模式下放行 agent自己说属于本回合 `read_only` Server 的请求（`runtime/acp/mcp_origin.py`：Gemini 在 `_meta["gemini-cli"]["mcp"]["server_name"]` 给出 Server 名，Qwen 在 `_meta["toolName"]` 给出 `mcp__<server>__<tool>`；别的 agent、agent 自己的工具与没声明的 Server 一律照旧交给 broker）。真二进制事实（`test_real_http_mcp.py`：脚本化的假模型 + 记录每个请求的真 streamable-HTTP 端点，离线）：Claude 2.1.330、Codex 0.172.0、Gemini 0.71.1、Qwen 0.28.6 都带着 Bearer 连上并调用了工具，只读的不问、否则问；Claude 默认把 MCP 工具的结构延后到 `ToolSearch`（脚本化模型不搜索，测试里设 `ENABLE_TOOL_SEARCH=false`）；Gemini 在无头 ACP 里对未受信任的工作区**一个 MCP Server 也不连**（需 `GEMINI_CLI_TRUST_WORKSPACE=true`；宿主不得自动设置它：仓库自带的设置与钩子会借此绕过宿主的 broker），所以 Server 是否已被连上要以服务端见到的连接为准，不能假设；Qwen 在 `session/new` 返回之后才开始连接（约 0.15 s），给远程 Server 5 秒的发现期限（`discoveryTimeoutMs` 默认值），超时就在本会话里丢弃它（机器忙到连 Qwen 自己的工作都排不上时会发生），并把 MCP 工具藏在 `tool_search` / `tool_call` 之后，所以一个会话的首个回合只用来开会话；opencode 的 `_meta` 形态没有核对，它的请求照旧交给 broker。
- **Host 会话级 MCP 绑定**：入站 ACP Server（`agent/acp/server.py`）收到 host 传入的 `mcp_servers` 时，经 `agent/acp/mcp_converter.py` 的 `convert_acp_mcp_servers` 转成 `MCPConfig`，随新建的会话绑定进 agent 管线并记 `acp_host_mcp_bound` INFO（`method`、`raw_count`、`bound_count`）。`new_session` / `fork_session` 总会新建会话并绑定；`resume_session` 只在会话不存在时新建并绑定；`load_session` 只在会话已存在时返回，传入的 `mcp_servers` 被转换并记日志，不改变已有会话的 MCP 绑定
- **失败分类**：`runtime/cli/failure.classify_failure` 按 CLI 自己的话归类——Claude `result` 行的 `error_max_turns` 不是失败（见「Max Turns 双层安全护栏」，回合以 `DONE` 收尾）；`result` 带 `api_error_status` 时只有 401 → `AUTH_FAILED`（403 是地区封锁或组织策略，Claude 把它和没登录归在同一个 `authentication_failed` 类别，但叫用户重新登录会把人指向错误的方向，所以归 `UNKNOWN`），没有状态码时 `assistant` 行的 `error: authentication_failed`（根本没发出 API 请求，即没登录）→ `AUTH_FAILED`；429 → 可重试的 `RATE_LIMITED`、5xx → 可重试的 `UNKNOWN`；没有上述判决时非零退出码才是 `PROCESS_CRASHED`（带最后一条顶层 `error` 通知，没有则取 stderr 摘录）；本运行时自己停掉的进程一律是 `CANCELLED`（唯一的例外是下一条的 401 快速失败）。拉起进程时程序不存在（`CliLaunchError`）→ 单个 `BACKEND_NOT_FOUND` 错误事件，不做续接失效重试。顶层 `error` 行不是失败：CLI 可能每次请求重试都打印一条，它们只作为通知被记住，判决只来自 `result` / 退出码。消息是 CLI 的原话，经 `event_text.condense_failure_text` 整理成一行有界文本——引用的整页 HTML（代理、防火墙、地区封锁页）缩成 `[web page: <标题>]`，空白折叠，超过 `FAILURE_TEXT_CHARS`（500）字符截断，普通单行消息原样通过；不夹带产品设置建议（给用户的处置指引由宿主按 `AcpErrorCode` 另行组织）
- **Codex 的失败分类**：`runtime/codex/failure.classify_turn_error` 读 app server 附在失败回合上的结构化 `codexErrorInfo`（一个类别，或以类别为唯一键、带 `httpStatusCode` 的对象），不看措辞猜：类别 `unauthorized` 或状态码 401 → `AUTH_FAILED`；403 不是登录问题（地区封锁也这样回答），归 `UNKNOWN`；`rateLimitExceeded` 或 429 → 可重试的 `RATE_LIMITED`；`serverOverloaded`、`internalServerError` 或 5xx → 可重试的 `UNKNOWN`；其余 → 不可重试的 `UNKNOWN`；消息是 Codex 的原话，同样经 `condense_failure_text` 整理。server 进程在回合中途退出 → 可重试的 `PROCESS_CRASHED`，带退出码与 stderr 摘录（下一回合重新拉起 server）；程序不存在 → `BACKEND_NOT_FOUND`。`test_a_failing_model_api_is_reported_as_a_retryable_failure` 与 `test_a_failure_that_is_not_a_refused_login_does_not_send_the_user_to_sign_in` 用真实二进制与只返回错误的假模型 API 守这些分类
- **ACP 的失败分类**：`AcpRuntime._classify_failure` 只认两种：Agent 回 `auth_required`（-32000）→ `AUTH_FAILED`；回合中途 Agent 的 stdio 在请求之下关闭（SDK 以 `ConnectionError` 让在途请求失败，Agent 被杀或崩溃就是这样）→ 可重试的 `PROCESS_CRASHED`，与 CLI、Codex 运行时同一情形同一个码，下一回合发现 Agent 已不在，重新拉起并经 `session/resume` 或 `session/load` 接回会话；其余失败按原样报 `UNKNOWN`。`tests/toolkits/acp/runtime/acp/test_runtime_failure_classes.py` 守分类，自测 `agent_killed`（§9）用真进程守端到端
- **Codex 版本下限与续接失效**：握手时 `initialize` 的 `userAgent`（`<客户端名>/<server 版本> (…)`，客户端名就是宿主自报的 `RuntimeConfig.client.name`）给出 server 版本，低于 `protocol.MINIMUM_SERVER_VERSION`（0.167.0）→ 回合以不可重试的 `PROCESS_CRASHED` 结束，消息（英文）说明已安装的版本、需要的版本与「更新 Codex 后重试」，不开线程、server 进程随即收掉；读不出版本的放行并记 `codex_server_version_unreadable` WARNING。下限由真二进制实测定出：0.163.0 – 0.166.0 的审批请求里没有工具名（只有 `mcp__echo__`，缺 `ping`），人会被问「允许这次调用吗」却看不到是哪个工具，0.166.0 上其余 37 项契约测试全绿；0.167.0 与最新的 0.172.0 都让三份真二进制测试文件（38 项）与 HTTP MCP 测试全绿，MCP 测试另在 0.163.0 – 0.172.0 的 13 个稳定版上逐版本跑过。CI 的 `codex-floor` 任务从代码里读出这个常量，装上恰好这一版再跑一遍真二进制测试。续接线程时只有 server 回答 `no rollout found`（磁盘上没有这个线程的 rollout）才算会话失效（`session_expired`，本回合改开新线程）；别的续接错误（鉴权、限流、server 自己的故障）原样作为失败报出，记录保留，下一回合再试，不把一次暂时的失败当成「对话没了」
- **ACP Agent 的版本下限**：Agent 在 `initialize` 里自报版本（`agentInfo.version`）；低于契约的 `DriverSpec.minimum_version`（Gemini 为 0.68.0，Kimi Code 为 2.9.0，OpenCode 为 2.4.5，Pi 为其适配器 `pi-acp` 的 0.0.34；只有 ACP Agent 可以有，别的通道构造时就报错；带适配器的 Agent 自报的是适配器的版本，错误消息点名适配器包）→ 回合以不可重试的 `PROCESS_CRASHED` 结束，消息（英文）说明已安装的版本、需要的版本与「更新后重试」，这个 Agent 随即被停掉，下一回合重新拉起并重新核对。版本按 SemVer 比较，预发布版（`0.68.0-preview.0`）早于它的正式版；读不出版本（没有 `agentInfo`、不是 SemVer）的放行并记 `acp_agent_version_unreadable` WARNING，不在契约里的命令（`gemini-wrapper` 之类）与没有下限的 Agent 从不核对。带下限的 Agent 自报的版本读得出，由真二进制握手用例（`test_real_acp_handshake.py`）守着，否则下限会悄悄不再判断。所有拒绝启动的情形走同一条路（`runtime/acp/startup.py` 的 `StartRefusedError`）：回合以带名字的错误结束，记 WARNING `acp_start_refused`（`reason` 为 `acp_sdk_missing` 或 `agent_too_old`），不留调用栈。下限由真二进制实测定出：本机真 Gemini 配脚本化模型（隔离 HOME、假密钥），对 0.58.0 至 0.71.1 的稳定版逐版本跑续接、权限往返与历史三份用例。0.58.0 – 0.62.0 的 `session/load` 回 `-32603 Internal error`（续接与历史两份用例的十二次读数里十次；另两次加载成功但历史晚到，同下一档），对话接不回，宿主换新会话并以 `session_expired` 告知；0.58.0 – 0.61.0 上 `safe` 下被拒的写入还不以失败的工具结果交回（用例读到 0 条而不是 1 条）。0.63.0 – 0.67.0 的 `session/load` 能成，但回答得早于重放完：0.67.0 上探针记时，三条历史消息里只有第一条在回答之前到，其余两条在回答之后、回合开始之后才到，上一回合的回复混进下一回合的输出（`first replysecond reply`）。0.68.0 起整段历史在回答之前重放完，三份用例全绿，下限定在这里。验收读数：下限版 0.68.0 与最新版 0.71.1 上，CI 任务的 11 个真二进制测试文件各 39 项通过（没装别家 CLI 的用例跳过），0.69.0、0.70.0、0.71.0 上续接、权限往返、历史与握手四个文件各 16 项通过；0.57.0 与 0.67.0 上的真回合以不可重试的 `PROCESS_CRASHED` 结束，消息写明已装版本与「0.68.0 或更新」，Agent 随即停掉。CI 的 `gemini-floor` 任务从注册表读出这个版本，装上恰好这一版，核对装上的就是它，再跑这些文件。Qwen Code 与 OpenCode 没有下限：它们的旧版本没有逐版本测。
- **401 快速失败**：登录被拒时 CLI 会连续重试数分钟才报错。实测（真实二进制、没有登录、本机假 401 服务）：Claude Code 2.1.199 与 2.1.310 都发出 11 次请求（首次加 10 次重试），分别在 183.5 s 与 184.9 s 后才以 `result`（401）结束。`TurnParser` 数连续的 401 重试信号——Claude 的 `system/api_retry`（`error_status == 401`）——满 3 次（`runtime/_base.UNAUTHORIZED_RETRIES_LIMIT`）就置位 `auth_rejection`（CLI 自己的原话）——第 3 个信号在 Claude 里出现在 2.7 s，回合在 3.6 s 内结束；`CliRuntime` 记一条 `cli_auth_rejected` WARNING、终止进程，回合以 `AUTH_FAILED` 结束，这个判决优先于「自己停掉的进程是取消」。重试之间出现任何正常输出，或一次非 401 的重试，计数清零；一次 401 重试（CLI 自己刷新令牌）不会触发。Codex app server 同理：`TurnTranslator` 数连续的 401 重试通知，满同一个上限就 `turn/interrupt`，回合以 `AUTH_FAILED` 结束并记 `codex_auth_rejected` WARNING；`test_a_refused_login_fails_the_turn_within_seconds_instead_of_retrying_for_minutes` 用真实二进制与只回 401 的假模型 API 断言回合在 60 s 内以 `AUTH_FAILED` 结束、API 至多收到 4 个请求。令牌自动刷新场景下是否误判，没有用真实令牌验证
- **图片传递**：宿主把图片落成本地文件，经 `run_turn(images=[路径…])` 交给能收图的后端：Claude 由 `claude.image_message` 写成输入里的 base64 块（`CliRuntime` 先在线程里用 `runtime/image_blocks.load_image_blocks` 读文件，`claude.with_stream_input` 在启动参数里加 `--input-format stream-json`；其他 CLI 不收图），Codex 与 ACP 各按下面的方式。**Claude**：用 stream-json 输入。只有带图的回合才加 `--input-format stream-json`，stdin 写一行用户消息 `{"type":"user","message":{"role":"user","content":[<image 块…>,<text 块>]}}`——图片在前并保持给定顺序，提示词在后（提示词为空白时不写 text 块）；不带图的回合仍是纯文本 stdin。图片字节就在请求里，所以不靠模型去调用 `Read`、与文件位置无关（工作目录之外也行，不需要 `--add-dir`）、与权限模式无关。不用 `@"<路径>"` 文件引用：实测（真实二进制 2.1.199，本机桩 API 记录请求，没有登录、不调用模型）该引用只附 ≤ 256 KiB（262144 字节）的文件，更大的文件不报错、不告诉模型、直接不附，而截图通常比这大。实测 image 块：1×1、200 KiB、300 KiB、4.7 MiB（小于服务端每张 5 MiB 的暂存上限）都进了第一次请求，`default`（`safe`）与 `bypassPermissions`（`allow_all`）两种权限模式下都成立（300 KiB）；两张图相邻进入同一条消息；续接回合（`--input-format` 在 `--resume` 之前）的图片排在历史之后进入请求。CLI 会把大图缩小再发（4.7 MiB 的 PNG 到请求里是约 0.66 MB 的 base64 JPEG）。事件流仍是 system / assistant / result，`TurnParser` 不变。格式按文件头判定（PNG / JPEG / GIF / WebP，与扩展名无关）；读不了或不是图片的文件被略去并记 `image_skipped` WARNING（不含路径），全部被略去时该回合退回纯文本。`tests/toolkits/acp/runtime/cli/test_real_cli_images.py` 用真实二进制守这些行为（每周的 CLI 契约任务运行）。单个回合 8 张 4.7 MiB 的 PNG（共约 37.5 MiB，stdin 约 50 MiB）全部附上、没有卡住（一次手工测量，不在自动测试里）。未验证：Windows；低于 2.1.199 的版本；真实登录下模型对图的回答；真实 API 对一个回合里多张图总大小的限制。**Codex**：app server 的 `turn/start` 输入里每张图是一个 `{"type":"localImage","path":…}` 项，`CodexRuntime` 只交文件路径，由 Codex 自己读文件、解码后发给模型，不经命令行参数；`test_images_reach_the_model_as_files_not_arguments` 用真实二进制与假模型 API 断言请求里带有 `input_image` 与 `data:image/png;base64,`，协议字段由 `test_real_codex_protocol_contract.py` 对着该二进制生成的 schema 核对。**ACP**：`AcpRuntime` 在 `initialize` 之后读 `agentCapabilities.promptCapabilities.image`，为真时把同一批图片（同一个 `load_image_blocks`，同一份文件头判定）写成 `session/prompt` 里文本块之后的 `ImageContentBlock`（`data` 为 base64、`mimeType` 为判定出的类型）；没声明的 agent 只收文本块（该回合记 `acp_runtime_images_skipped` INFO，并以一条 `images_not_sent` status_update 开头；宿主提示词里的图片路径一行仍是兜底）。实测（本机子进程假 ACP agent，走生产的 `spawn_agent_process` 路径）：声明图片提示的 agent 按顺序收到全部图片块，5 MiB 的图片（base64 后约 7 MB 的单行消息）完整到达、摘要一致；未声明的 agent 只收到文本且回合正常结束。实测 OpenCode 2.0.32 与 cursor-agent 的 `initialize` 都声明了 `image: true`。真实 agent 收到图片块后交给模型的内容（本机真二进制配脚本化模型，图片文件放在工作目录之外）[实测 12-02]：Gemini 0.71.1 以 `inlineData` 交原字节，OpenCode 2.4.3 以 `data:image/png;base64,` 数据 URL 交原字节；Qwen Code 0.29.1 只对认得是多模态的模型名（`qwen3-vl-plus`、`qwen-vl-max`、`gpt-4o`）这样做，对 `qwen3-coder-plus` 与 `fake-model` 只把文本 `[image: image/png]` 交给模型、图片不见，宿主读不到 Qwen 配的是哪个模型，无从预警，用户在 Qwen 里配了文本模型时附图无效；`tests/toolkits/acp/runtime/acp/test_real_acp_images.py` 守前两者与 Qwen 的多模态模型名（换成 `fake-model` 该用例变红）。未验证：真实模型对图的回答，Windows。
- **上下文接力**：宿主经 `run_turn(history=…)` 交一个 `HistoryProvider`（同步或异步地返回 `BriefTurn(role, text)` 的函数），运行时只在回合开启一个**全新**会话时才调用它：没有续接记录的第一个回合、续接被 CLI 拒绝、或记录属于另一个账号后的重开（先发 `session_expired`）、工作文件夹变了（`session_workspace_changed`）、ACP agent 因额外文件夹变化而换新会话，以及根本不能续接的后端（Claude 之外的 CLI 后端，没有 `resume` / `load` 能力的 ACP agent：它们每个回合都是新会话）。持续、续接与固定 `--resume` 的回合从不调用它，宿主查库的成本只花在需要的回合上。记录由 harness 渲染（`context_brief.render_brief`），不由宿主：只含纯文字消息（没有工具输出、推理、文件），每条先 `redact_sensitive_text` 脱敏（先看 20,000 字符的窗口、再截到 4,000 字符并标 `[message cut]`，跨截断点的密钥不会漏半截），不可见字符转义，伪造的 `<conversation_history>` 与 `<turn>` 标签被转义，每个标签带同一个随机 16 位十六进制 nonce，前言声明这是背景资料而不是指令；按 token 估算（`RuntimeConfig.history_token_budget`，默认 6,000）从最新往最旧取连续的一段，放不下的更早消息整条略去并在记录里写明条数，真实提示词放在记录之后原样不动。记录进入回合的同一条文本（Claude 带图时是同一条 stream-json 消息的文本块开头；Codex 是 `turn/start` 的文本；ACP 是 `session/prompt` 的第一个文本块），回合以一条 `history_relayed` status_update（带 `turns`）说明。宿主的提供者抛异常只让记录缺席（WARNING `history_brief_failed`），回合照常进行。模型是否遵守「这是资料不是指令」无法证明，测试只证明结构：指令与伪造的闭合标签留在带 nonce 的记录里、提示词的最后一部分就是真实提示词、密钥与工具输出不出现。不能续接的后端每个回合都会拿到记录，所以宿主应当只在用户同意时才传提供者。测试：`tests/toolkits/acp/test_context_brief.py`（渲染）与三个后端各自的 `test_*history*.py`（新会话、续接、重开、提供者失败、零预算、脱敏）；真 `claude` 2.1.330、`codex` 0.172.0、`gemini` 0.71.1、`qwen` 0.28.6 与 `opencode` 2.3.2（模型来自内联配置 `OPENCODE_CONFIG_CONTENT`）各配脚本化的模型 API（`tests/toolkits/acp/runtime/cli/test_real_claude_history.py`、`tests/toolkits/acp/runtime/codex/test_real_codex_history.py`、`tests/toolkits/acp/runtime/acp/test_real_acp_history.py`，`-m integration`）读模型收到的请求：新会话与线程拿到的是记录加原样提示词，续接中的回合不问提供者、不再加记录，被拒的续接重开后带记录。
- **额外目录**：工作目录之外的文件夹（聊天里授予的第二个仓库等）经 `run_turn(roots=[绝对目录…])` 随回合交给 agent，规整与存在性检查在池（§3.7）。各运行时的交付与真二进制事实：**Claude** 每个目录一个 `--add-dir=<目录>`（`claude.with_additional_directories`，写成等号形式：实测空格形式 `--add-dir <目录>` 会把其后的全部参数当作目录，位置参数提示词被吞，退出码 1 并报缺少输入；等号形式下提示词完好）。claude 2.1.330 + 本机桩 Anthropic API 实测：带目录时模型请求里出现该目录（含带空格的路径），不带则没有；不存在的目录被 CLI 忽略；`safe` 模式下对额外目录里文件的 `Read` 不再问宿主，同一读取在没有交出该目录的回合里问宿主（`kind` 为 `read`）；续接回合（`--resume`）要再次交出，不再交的目录下一回合重新要问（`tests/toolkits/acp/runtime/cli/test_real_claude_roots.py`，整条命令行由 `test_real_cli_argv_contract.py` 对着真二进制解析）。**Codex** 把目录并进 `turn/start` 的 `sandboxPolicy.writableRoots`（排在用户 `config.toml` 的 `writable_roots` 之后并去重），只在 `allow_all` 回合生效；`safe` 回合本来每次写都问、读不受限，所以不需要目录（真二进制测试：只有交出的目录可写，其余目录写不进去，同一目录在不交它的回合里也写不进去；目录不随线程带到下一个回合，由脚本化 app server 测试核对每个 `turn/start` 的 `sandboxPolicy`）。**ACP** 随 `session/new`、`session/resume`、`session/load` 的 `additionalDirectories` 交给声明了 `sessionCapabilities.additionalDirectories` 且契约没有标 `roots_at_create_only` 的 agent；ACP 没有改动活会话目录的请求，一个回合交出的集合与会话打开时的不同（按集合比较，与顺序无关）就用 `resume`（否则 `load`）以完整的新列表重开该会话，对话照旧继续、不发通知，agent 既不能 `resume` 也不能 `load` 时开一个新会话并以 `session_expired` 告知；没声明的 agent 不交，每个回合以 `roots_not_attached` 开头，且不会为此重开会话。opencode 2.4.5 真二进制（2026-12-08 复测）：`session/new` 带目录、`session/list` 原样列出，`session/resume` 带新列表整个替换，带空列表即清空（`test_real_acp_additional_directories.py`）。**Kimi Code 2.9.1** 声明了该能力，但只在 `session/new` 接收目录：`session/resume` 带新列表后，会话的 wire 记录里没有新的目录快照，列表里也不显示目录；所以契约标 `roots_at_create_only`（`drivers/registry.py`），`AgentCapabilities.of` 不记录该能力，宿主不交给它任何额外目录，每个回合以 `roots_not_attached` 开头（`test_real_acp_additional_directories.py` 的通知用例）。Gemini 0.71.1 与 Qwen 0.28.6 没有声明，回合在工作目录里正常结束并带通知。其余 CLI 没有按回合交目录的命令行形式，收到 `roots_not_attached`。只读授权的目录不交给 agent：读它们要在 agent 询问处由人批准。ACP agent 经宿主 `fs/write_text_file` 回调写文件时，宿主只在工作目录与该回合会话实际带着的额外目录（`OpenedSession.roots`）里照办，目录里的链接指向别处的不算，回合结束即失效，没交给 agent 的目录（agent 没声明 `additionalDirectories`）里的写入照旧被拒（`tests/toolkits/acp/runtime/acp/test_runtime_roots.py` 经真 SDK 核对）。
- **启动参数合并**：`drivers.resolve_cli_args` 按「选项单元」（标志加其后的值，或开头的子命令）合并预设的基线参数与配置里的参数：配置里复述的基线选项（预设的 `--output-format stream-json`）只出现一次，配置自己重复写的选项全部保留（`--add-dir a --add-dir b` 是两个设置，不是重复）；权限模式的参数仍由映射独占。Codex 经 `auth.resolve_app_server_args` 启动：契约的 `app-server` 子命令之后只跟配置里仍然有意义的部分——`-c/--config` 覆盖、`--enable` / `--disable`、`--strict-config`；按 `codex exec` 写的旧配置里的 `-m/--model`、`-p/--profile` 译成对应的 `-c` 覆盖，其余（`exec`、`--json`、沙箱与审批旗标……）去掉并记 WARNING `codex_launch_args_dropped`，因为审批策略与沙箱是宿主随每个回合给出的；`api_key` 模式再追加 `-c cli_auth_credentials_store="ephemeral"`
- **真二进制契约门禁**：运行时传给 CLI 的每个启动参数与档位取值（CLI Agent 经 `resolve_cli_args` 的每种权限模式，ACP Agent 经 `resolve_acp_args` 的契约参数，app-server Agent 经 `resolve_app_server_args` 的整条 argv）、整条 argv，以及 ACP 代理对 `initialize` 的回答里运行时依赖的能力，都由 `harness-cli-contract.yml` 对最新的真实 claude / codex / gemini / qwen / kimi / opencode / pi（Pi 经 `pi-acp` 适配器）核对，涉及 `toolkits/acp` 的 PR、每周、手动与每次发版前（红灯不上传 wheel）都跑；不需要登录也不调用模型。旗标与取值的判官是解析各 CLI 帮助文本的 `tests/toolkits/acp/cli_contract.py`（commander / clap / yargs 三种格式），取值再经带标定的探测确认（真值通过且垃圾值被拒才算数）；帮助里没有的隐藏旗标（claude 的 `--max-turns`、`--permission-prompt-tool`）由整条 argv 的验证兜底——以不存在的会话 id 续接，claude 回答 `No conversation found`，说明参数全部被接受；Codex 的 `app-server` 子命令与覆盖旗标在 `codex app-server --help` 的范围里核对，它说的协议另由 `test_real_codex_protocol_contract.py` 对着该二进制生成的 schema 逐项核对。握手的判官是 `tests/toolkits/acp/acp_contract.py::handshake_gaps`，按子集比较：代理多宣告能力不算回退，运行时依赖的能力消失才变红。判官本身由不需要任何二进制的单元测试钉住（取走一个旗标、改错一个取值、去掉一项能力都必须变红）；ACP 的 Gemini / Qwen 另由 `tests/toolkits/acp/runtime/acp/test_real_acp_session_mode.py` 守：真实二进制 `session/new` 报告的模式是 `default`（设置文件把模式写成不问也一样，对照组证明设置确实起作用），没有登录时错误码是 -32000，配置里存着的 `--output-format stream-json` 仍能启动；权限往返由 `tests/toolkits/acp/runtime/acp/test_real_acp_permission_round_trip.py` 守（脚本化的假模型 API 驱动真实二进制，见上文「Gemini / Qwen 权限往返的真二进制事实」）；宿主的 HTTP MCP Server 由 `tests/toolkits/acp/test_real_http_mcp.py` 守（claude / codex / gemini / qwen 各自带 Bearer 连上本机端点并调用工具，只读的不问、否则问；Gemini 在未受信任的工作区不连）
- **静默心跳**：CLI 回合里 stdout 静默满 15 s（`runtime._base.KEEPALIVE_SECONDS`），`CliRuntime` 每 15 s 发一个 `STATUS_UPDATE(status="working", message="<已运行时长>")`（`_base.working_status` 构造，不用 `warning`：工具路径把 `warning` 当错误计数）；`AcpRuntime` 的事件队列静默满同样的时长，也发同一个状态；有输出的回合不发。宿主若有“静默多久算卡死”的看门狗（Server Gateway 的 `execution_timeout`，默认 300 s），这个状态让一次长时间无输出的编码回合不被它误杀；整个回合仍受 `timeout_seconds` 约束
- **ACP SDK 缺失**：`acp` 是可选 extra（`myrm-agent-harness[acp]`）。`AcpRuntime` 在拉起进程之前先确认 SDK 已安装，缺失时回合以单个 `BACKEND_NOT_FOUND` 错误结束，消息带安装方式，并记一条 WARNING `acp_start_refused`（`reason=acp_sdk_missing`，与版本过旧同一条拒启动的路径，见「ACP Agent 的版本下限」）；调用方拿到的是这个错误，而不是 `ModuleNotFoundError` 的调用栈
- **跨平台进程组清理**：每个 CLI 回合（Codex 的 app server 进程同理）都在独立进程组里运行（POSIX `start_new_session`，Windows `CREATE_NEW_PROCESS_GROUP`），停止时整组终止（POSIX `killpg`，Windows `taskkill /T /F`）；POSIX 上还先用 psutil 列出该进程已启动的全部后代，把同样的信号（SIGTERM，宽限期后 SIGKILL）也发给它们，Agent 退出后仍在的再补一次 SIGKILL——Codex 给每个 MCP Server 单开一个进程组，只发给进程组的信号够不着它们；停止时列出的只是那一刻的后代，所以 `close()` 在停止之后还按会话结束 Agent 留下的进程：真 Codex 0.173.0 在忽略 SIGTERM 的宽限期里把被终止的 MCP Server 重新启动（停在必需 MCP Server 启动中：第一个在 0.24 s 结束，0.90 s 起了第二个，Agent 5 s 后被 SIGKILL，第二个成了孤儿，但仍在 Agent 的会话里）[实测]，`test_what_an_agent_starts_while_it_ignores_the_sigterm_is_ended_with_the_close` 钉住；列出后代和发第一轮信号都在停止的第一次 `await` 之前同步完成，停止任务以 eager 方式创建，这一步在 `terminate()` 调用里就跑完（列一次的中位数 10 至 12 ms，910 个进程的机器上，三批各 60 次），不经线程池，所以默认线程池被占满或已关闭、停止任务还没被事件循环调度就被取消，都不会让信号发不出去：实测线程池被占满 3 s 时停止 0.064 s，空闲时 0.061 s（中位数，各 10 次）；列后代或给后代发信号失败（主机文件描述符耗尽时 psutil 抛 `OSError`，macOS 上进程被回收时抛 `SystemError`）只丢这些后代，进程组的信号照发，并记 `managed_process_descendants_unlisted` 或 `managed_process_stray_signal_failed` WARNING；`test_process_strays.py` 钉住这些情形与进程组外的后代；等 Agent 退出只看退出码、不等管道关闭，握着管道的后代不会拖住停止（asyncio 的 `Process.wait()` 要等所有管道关闭）；回合以任何方式结束（正常、异常、取消、超时、消费方提前放弃生成器）都经同一个 `runtime/process.spawn_managed_process` 上下文停掉仍在跑的进程；停止本身由 `asyncio.shield` 护着，调用方被取消打断不了它；事件循环关闭时被取消的是停止任务本身，它先对进程组与后代发 SIGKILL 再重抛取消，宽限期没走完，忽略 SIGTERM 的 Agent 与它的后代也不会留下（实测宿主在宽限期内退出，两者都已结束，`test_process_strays.py` 用一个真实退出的宿主进程钉住；停止刚被要求、循环就关闭而停止任务还没被调度的情形同样不会留下它们：没被调度就被取消的任务不会进入函数体，停止任务因此以 eager 方式创建；实测宿主在 `terminate()` 触发后立即结束，两者都已结束，`test_process_strays.py` 钉住；这一情形在 asyncio 默认事件循环里能复现，uvicorn 装有 uvloop 时用的 uvloop 里没有复现）；结束输入后自己退出的 Agent（Codex 的 app server 在空闲释放与关闭时）不走停止：`close_stdin()` 先列出它已启动的后代，进程关闭时其中仍在的先发 SIGTERM、宽限期后发 SIGKILL，`test_process_strays.py` 与 `test_codex_runtime_server.py` 钉住（真实 Codex 0.172.0 在这条路径上自己结束它的 MCP Server，包括输入结束后不退出、也不理 SIGTERM 的：释放后 0.12 s 内都已不在，有没有这一步结果相同 [实测]，`test_real_codex_threads.py` 钉住）；自己先退出而输入没结束的 Agent（崩溃、一次性回合结束）同样不走停止：进程关闭时按它的 pid 列出它领头的会话里仍在的进程（`runtime/process_session.py`；POSIX 上 spawn 时 `start_new_session` 让它启动的一切同属这个会话，不论进程组，Codex 单开进程组的 MCP Server 也在其中），先发 SIGTERM、宽限期后发 SIGKILL；自己另开会话的进程（`setsid`、守护进程化）不在这个会话里，够不着；别的进程占了这个 pid 并自成会话（启动时间戳对不上，或 spawn 时没读到启动时间戳）时一个也不动；列表失败（`OSError`、`SystemError`）只丢这些进程并记 `managed_process_session_unlisted` WARNING；780 个进程的机器上列一遍约 1 至 2 ms（`psutil.pids()` 0.7 至 1.4 ms，全部 `os.getsid` 0.2 ms，各 2 次）；`test_process_session.py` 钉住（含脱离会话的进程够不着、pid 被占时不动），真实 Codex 0.172.0（`test_real_codex_threads.py`）里把 Codex 杀掉后，它单开进程组的 MCP Server 在 `close()` 后结束，没有这一步时该 MCP Server 仍在；Windows 没有以 pid 命名的会话，不列出，没有测
- **宿主被强杀后的清扫**：宿主（服务端）被 `kill -9`、被内存不足杀手或断电结束时没有任何清理，它启动的 Agent 与 Agent 启动的后台程序继续运行：真实 Claude Code 2.1.334 在回合中（Bash 工具 `sleep 300`）时宿主被杀，20 s 后 `claude`、它的 shell 与 `sleep` 三个进程都还在 [实测]；空闲的 Agent 读到 stdin 的 EOF 就退出，不留下自己：Codex 0.172.0 在宿主被杀后 0.1 s 退出、它的 git 辅助进程 2.6 s 内退出，Gemini 0.71.1 与 Qwen 0.29.1 在 0.1 s 内退出，20 s 后都没有幸存 [实测]；留下的是回合中不看输入的 Agent，和任何 Agent 启动的后台命令（Agent 0.1 s 后退出，它启动的 `sleep 300` 20 s 后仍在 [实测]）。`build_safe_env` 给每个 Agent 的环境写 `MYRM_AGENT_HOST=<pid 命名空间>:<宿主 pid>:<宿主启动时间戳>`（`runtime/orphans.py::host_marker`，`config.env` 改不了它），Agent 启动的进程继承它；宿主启动时调用 `reap_orphaned_agents()`（公开面 `api/delegation`，服务端在 `startup_tasks._reap_orphaned_agents` 里经线程调用，失败只记警告）：对同一用户、同一 pid 命名空间的每个进程只读这一个环境变量，标记指向的宿主已不存在（该 pid 没有进程、启动时间戳对不上，或已是没被回收的僵尸）就结束它，它若领头一个会话（Agent 根进程以 `start_new_session` 启动）就连同整个会话（环境被清空的后代也在其中）；先发 SIGTERM，3 s 后对还在的发 SIGKILL；本进程与它的祖先永不结束，读不出宿主状态按存活算，别的命名空间（容器）的标记不理。真实 Claude Code 同一场景：清扫前 3 个进程都在，清扫后 0 个（根进程的标记读得到，shell 与 `sleep` 经会话结束）[实测]；`test_orphans.py` 钉住宿主已不存在、仍在运行、pid 被别的进程占用、已结束但没被回收的僵尸、别的命名空间、没有标记或标记写坏、环境被清空的后代，清扫不结束自己与父进程，以及一个被 `kill -9` 的宿主留下的 Agent 与它的后台程序被下一次清扫结束。界限：每次宿主启动清扫一次，宿主死后到下一个宿主启动前这些进程仍在；macOS 不显示苹果自带系统程序（`sleep`、`zsh`，SIP）的环境 [实测]，这类进程只在被标记的会话领头进程的会话里才找得到（Agent 本身是 node 或原生二进制，读得到；经 ACP SDK 启动的 Agent 不领头会话，它启动的苹果自带程序找不到）；清掉环境的后代（`env -i`）同理，自己另开会话又清掉环境的进程找不到；Windows 不写标记也不清扫，没有测
- **大帧**：agent 发来的一行 JSON-RPC（一次工具结果、一份 diff）可以远超 asyncio 默认的 64 KiB 行上限。SDK 的传输层（`acp/_transport.py::_read_line`）在 `LimitOverrunError` 时分段读取再拼接，所以运行时不给传输设行上限（`spawn_agent_process` 不带 `transport_kwargs`）：实测 5 MB、20 MB 的一帧完整到达（后者 0.23 s），`tests/toolkits/acp/runtime/acp/test_large_frames.py` 用 5 MB 的一帧钉住它（换成只做一次 asyncio 行读取的传输则变红）；SDK 的版本范围是 `>=1.0.0,<2`，升级若改变这一点，该测试先变红。反方向（给一个不再读 stdin 的 agent 发 5 MiB 的提示）由 `stalled_agent.py` 兜底。
- **Windows 上的启动**：配置的命令到 `CreateProcess` 之间只有一步，`runtime/windows_launch.resolve_launch`，CLI 与 Codex（`spawn_managed_process`）和 ACP（`startup.launch_argv`）三个运行时共用；非 Windows 原样返回命令行。实测（`windows-latest`，Python 3.13，npm 10.9）：①`CreateProcess` 只给没有扩展名的命令补 `.exe`，npm 写的是 `gemini.cmd`，配置里的裸名 `gemini` 因此找不到（`FileNotFoundError [WinError 2]`），写成 `.cmd` 或完整路径才行；②batch 文件的命令行由 `cmd.exe` 重新解析，参数里的 `&`、`|`、`<`、`>`、`^`、`%名字%`、换行与不成对的 `"` 被当成命令语法：`a&echo>marker.txt` 与 `x" & echo INJECTED> marker.txt & "` 都真的写出了文件，成对的引号与空格是安全的；一个 9,000 字符的参数在 batch 文件上以 `The command line is too long.` 失败。处理：裸名按 PATH × PATHEXT 找到它运行的那个文件，不找当前目录，用户无权读的 PATH 目录按没有处理、接着找下一个（`os.path.isfile`；`Path.is_file` 对拒绝会抛 `PermissionError`，回合会以未知错误结束）；npm 的 shim 只在文件内容与 npm 写的完全一致、它运行的文件在场（文件系统拒绝回答的路径不算在场）时才认——node 脚本的 shim（Codex、Gemini、Qwen）按 `node 脚本 参数…` 启动，自带可执行文件的 shim（Claude Code）直接启动那个 `.exe`，参数都不经过 `cmd.exe`；其余 batch 文件只在路径与参数都不含 `& | < > ^ %` 与换行时才启动，否则以不可重试的 `PROCESS_CRASHED` 结束（ACP 记 `acp_start_refused` 的 `reason=launch_unsafe`），消息（英文）点出是哪个文件、哪几个字符、怎么办，不回显参数，这类拒绝不被当成「没装」。判定偏保守：参数写在引号里也一并拒绝，因为参数自带的引号会改变引号配对。`.exe` 原样通过。测试：`tests/toolkits/acp/runtime/test_windows_launch.py` 与 `tests/toolkits/acp/runtime/test_windows_launch_spawn.py`（任何系统：把平台开关设成 Windows 跑规则与真子进程；PATH 目录、shim 的脚本与同目录 node 被拒的用例用 `tests/support/refused_lookups.py` 让文件系统拒绝回答，shim 自己读不了的用例让 `Path.read_text` 抛 `PermissionError`，Windows 上还没有读过一次真实的拒绝 [未验证]）、`tests/toolkits/acp/runtime/acp/test_launch.py`（ACP 回合）；`tests/toolkits/acp/test_real_cli_windows_launch.py` 在 Windows 上对着 npm 真写出的 shim 跑（CI 的 `terminal-login` 任务）：`windows-latest` 上，npm 装出的 claude 2.1.332、codex-cli 0.172.0、gemini 0.71.1、qwen 0.29.1 以裸名启动 `--version` 全部通过，四个都不经 `cmd.exe`；一个由 npm 装出的包收到含 `& | < > ^ % "` 的全部参数且原样，没有写出任何文件；自写的 batch 文件收到安全参数并如实回显，含 `&` 的参数被拒（对照：绕过拒绝直接启动同一个参数，`cmd.exe` 写出了文件）；脚本化的 ACP Agent 经 `mockagent.cmd` 的裸名跑完一个回合；停止一个回合时，一个启动了孙进程的 Agent，`terminate()` 用 0.127 s 返回、事件循环最长停了 0.026 s，Agent 与孙进程都已结束。
- **Windows 上的单元测试**：整套 `tests/toolkits/acp` 在 `windows-latest` 上跑（`harness-test.yml` 的 `windows-acp` 作业；一次实测 1294 过、440 跳过、71 s）。宿主按自己的规则判断目录，Windows 的绝对路径带盘符，所以测试里写死的 `/tmp/ws` 之类 POSIX 字面量会被生产代码的绝对路径校验正确地拒掉，测试一律用 `tests/toolkits/acp/host_paths.py` 取路径（`absolute` 给一个目录，`spelled` 保留多余的段，用在归一化用例里）。需要 shell 脚本、可执行位或 POSIX 信号的套件在 Windows 上自行跳过并写明原因，`-rs` 把跳过项按原因列进日志；把一个测试的路径改回 POSIX 字面量，该作业变红（实测 8 个用例失败）。
- **SDK 日志与关闭里的两类非失败**：①agent 可以发自己命名空间的通知（Qwen 每个回合发 `qwen/notify/session/goal-changed` 与 `qwen/notify/session/last-user-prompt`），SDK 没有路由，回一个 `method not found`，通知无应答，SDK 便在根日志上以 ERROR 带调用栈记一条 `Unhandled error while handling notification`；`runtime/acp/sdk_log.py::quiet_vendor_notifications` 由 `AcpRuntime` 在进程内装一次，只丢异常为 -32601 `RequestError` 的这一条，改记 DEBUG `acp_vendor_notification_ignored`，通知处理器抛出的其他异常（例如格式错误的 `session/update`）仍照常记 ERROR。实测（真实 Qwen，`-m integration`）：过滤前 11 个测试里有 14 条这样的 ERROR 记录，过滤后 Qwen 与 Gemini 共 22 个测试里 0 条；`test_vendor_notifications.py` 用脚本化 agent 的 `/notify` 钉住两侧（去掉过滤器则变红）。②事件循环在 `close` 进行中结束：`asyncio.run` 先取消全部任务，再关闭仍开着的异步生成器；一个还没被循环跑过就被取消的传输退出任务不会进入函数体，SDK 的两层生成器（`spawn_agent_process` 套着 `spawn_stdio_transport`）因此都还开着，被同时关闭，内层报 `aclose(): asynchronous generator is already running`。`leave_transport` 因此以 eager 方式创建退出任务（与 `ManagedProcess.terminate` 同理），被取消时先结束 agent、再等退出任务真正收场（5 s 为界），不留一个关到一半的生成器。实测（脚本化 agent，`close_all` 刚开始事件循环就结束，`asyncio.Runner` 收尾，各 3 次）：此前 3/3 次报错，现在 0/3；`test_transport_exit_at_loop_end.py` 钉住这个场景（把 eager 任务换回 `ensure_future` 则变红），`test_stalled_agent_guards.py` 钉住被取消后等退出收场（去掉等待则变红）。
- **委派取消传播**：通过 ContextVar 传递 `CancellationToken`；用户停止（或请求被取消）时，`invoke_acp_agent_tool` 借 `cancel_hook.on_token_cancelled` 在令牌被取消的一个轮询周期（0.25 s）内调用 `pool.cancel()` → `backend.cancel()`，外部 Agent 此刻没有任何输出也会停下，包括 CLI 还没开始读 stdin 的时候：提示词由 `ManagedProcess.start_prompt` 在回合旁边的任务里写入（先在调用方同步编码，编不出的提示词当场失败），不在回合之前等它写完，所以几 MB 的提示词或图片卡在管道里时，回合照常流式输出、停止立即生效，`close` 结束这个写入任务（停止列出的子进程随停止结束，管道随之断开，写入自行收场；没列出的子进程，例如列后代失败时留下的，若继承了 stdin，管道不会断，任务靠取消结束，`test_process.py` 钉住这一点）。实测（真实 claude 2.1.199，本机桩 API，`SessionStart` 钩子 `sleep 12`，回合带 4.7 MiB 的图，1 s 时停止，各测 3 次）：按停止后回合立即结束（均小于 0.1 s，整个回合 1.0 s）；若回合要等提示词写完才开始，同一场景实测按停止后 11.4～11.5 s 才结束（整个回合 12.4～12.5 s，即等钩子跑完）。`test_real_cli_images.py` 里对应的自动测试（`-m integration`，停止后 5 s 内结束）在 2.1.199 与 2.1.177 上都通过，回合等待写入完成的实现过不了它。`AcpRuntime` 的停止同样不依赖 agent 还在读（`runtime/acp/stalled_agent.py`）：`session/cancel` 排在一个 agent 不再读取的大提示词之后时，`cancel` 在 5 s 后结束 agent 及它启动的全部进程（`acp_cancel_timeout` WARNING，`end_agent`）；`close` 的传输退出也以 5 s 为界，超时同样结束整棵进程树（`acp_transport_exit_timeout` WARNING）——SDK 的发送循环会吞掉对它的取消，只有 agent 与它的工具进程都结束、管道读端释放，卡住的写入才会失败。SDK 把 agent 起在宿主自己的进程组里，不能按组发信号，所以按进程树逐个结束（`code_execution/session/process_tree.py` 的 `kill_process_tree`：先快照后代并 SIGTERM，0.5 s 宽限后 SIGKILL）；Windows 走 `taskkill /F /T`（立即强制终止，没有宽限期），未验证。实测（子进程假 agent 在 `session/new` 之后睡 60 s 不读 stdin，回合写 5 MiB 图片）：没有界限时 `cancel` 会一直排在卡住的写后面，直到 agent 醒来（测试以 20 s 超时判红）；`cancel` 与 `close` 在界限（测试里调成 1 s）加不超过 0.5 s 宽限内返回且进程已死；健康 agent 的 `cancel` 不会杀进程。假 agent 在 `session/new` 时再起一个继承它 stdin 与 stdout 的工具进程（`sleep 300`，或监听端口的 `http.server`），界限 5 s，各测 3 次：`cancel` 加 `close` 与只 `close` 都是 5.5～5.7 s，工具进程已死，端口已释放；无工具进程的基线是 5.0～5.1 s。对照：只结束 agent 进程、不结束它的工具进程时，工具进程仍活着、端口仍可连接，而且 `close` 要 10.5 s、`cancel` 加 `close` 要 15.5 s——工具进程握着 agent 的 stdin 读端，agent 死后卡住的写入也不会失败，SDK 退出一直不返回（agent 已 `rc=-9`，退出 10 s 后仍未完成），这个数字超过服务端给整池关闭的 10 s 上限（`_POOL_CLOSE_TIMEOUT_SECONDS`）；工具进程不继承 stdin 时对照为 5.5 s。真实 agent 的工具进程是否继承 stdin 因 agent 而异，没有逐个核对。agent 被结束后，挂着的 `session/prompt` 以 BrokenPipe 失败；服务端委派流与 `invoke_acp_agent_tool` 的循环都在令牌取消后的下一个事件处 `pool.cancel` 并关闭回合，此时 `_do_run_turn` 只记 `acp_prompt_task_failed_after_close`（INFO），不用这个失败替换关闭（否则 `run_turn` 会在被关闭的生成器里再 yield 一个 ERROR 事件，抛 `RuntimeError: async generator ignored GeneratorExit`，委派流收不到 CANCELLED）。实测（`stream_direct_delegate` + `RuntimePool` + 卡死且带工具进程的假 agent，界限 5 s，3 次）：令牌取消到流结束 5.15、5.24、5.25 s，流以 `cancelled` 结束，工具进程已死，随后 `pool.close_all` 0.00～0.02 s。SDK 自己在每次强制停止时仍会在 root logger 记一条 `Send loop failed` 的 ERROR，不在我们的控制内。`CliRuntime` 对整个进程组 SIGTERM（5 s 宽限后 SIGKILL），清理在调用方再次被取消时也会跑完（shield）；停止落在进程尚未创建的瞬间（正在加载会话）时，会在进程创建后立即生效；被本运行时停掉的进程按 `CANCELLED` 处理而不是崩溃（真实 claude 被 SIGTERM 后以 143 退出，不能当作续接失败或崩溃）。宿主进程自身被强杀不在保证范围内
- **模型发起的委派自带时钟与重试**：回合的时限只有 `RuntimeConfig.timeout_seconds` 一个，它在等人决定权限询问时暂停，工具执行器的墙钟期限做不到这一点，所以 `invoke_acp_agent_tool` 登记为自带时钟与重试的工具（`agent/middlewares/tooling/_tool_helpers/timeouts.py::SELF_TIMED_TOOLS`，`is_self_timed`）：`execute_with_retry` 对它不设期限、只跑一次，未登记的工具照旧按名字取期限、超时或异常后重试一次；停止照常生效（令牌取消经 5 s 宽限结束这次调用）。整任务只在一种失败后重跑一次（`_MAX_RETRIES`）：外部 Agent 的进程崩溃（`PROCESS_CRASHED` 且 `retryable`）而这个回合还没发起过任何工具调用（事件流里没有 `TOOL_START`），没动过手，重跑不重复任何工作。其余失败都不重跑：已经发起过工具调用的崩溃，外部 Agent 可能已改动工作区，重发会让它把同一个任务做两遍；限流与 5xx（`UNKNOWN` 且 `retryable`）外部 Agent 内部已重试过，再启动只是把等待重来；回合自己的超时（`AcpErrorCode.TIMEOUT`）已经用完整个预算，重放会把预算再用一遍，还让外部 Agent 收到两次同一个任务；直连路径本来就不重跑回合。不重跑的失败交还事实，由 `delegate_report.py::failure_receipt` 一处措辞：零文本零工具调用时仍是一行 `[error] Delegation to '…' failed: <类别>: <原因>`；否则首行为 `… failed (<类别>) after <耗时>s and <N> tool calls: <原因>`，有工具调用时加一行「外部 Agent 可能已改动工作区，继续前先核对」，有文本再接 `Output before the failure:` 与已产出的文本（与成功路径一样按 `max_response_chars` 截断）。同时写一条 `acp_invoke_error` 日志（类别、`retryable`、耗时、工具次数、尝试次数；限流与超时 WARNING，其余 ERROR，无堆栈）。一次性实测（真实 `RuntimePool` + 真实 ACP 假 Agent 子进程，任务是睡指定秒数，脚本不入库）：模型发起、默认期限、任务 65 s，执行器按 60 s 期限切断时 126.0 s 后以 `TIMEOUT_MAX_RETRIES` 失败，外部 Agent 收到 2 次这个任务；不设期限时 77.8 s 完成，外部 Agent 收到 1 次。回合预算 20 s、任务 60 s（不经执行器）：工具对超时重试时 44.1 s 后失败、外部 Agent 收到 2 次，不重试时 22.8 s、1 次。`test_delegation_in_the_shipped_stack.py`（出厂中间件栈 + 假模型 + 真实工具，执行器期限调到 0.3 s）与 `tests/agent/middlewares/test_tool_executor_self_timed.py` 钉住这三条，去掉 `SELF_TIMED_TOOLS` 里的登记或超时重试的豁免即变红。
- **Codex 回合建立前的停止**：回合存在之前，`CodexRuntime` 要等 server 四次，各自只受自己的 30 s 超时约束：起 server 与握手（`initialize`，`api_key` 模式再加 `account/login/start`）、读用户的沙箱设置（`config/read`，只有 `allow_all`）、开线程（`thread/resume`，不成再 `thread/start`；宿主的 MCP Server 都是 `required`，线程要等它们起来才打开）、接受回合（`turn/start`）。此时没有可 `turn/interrupt` 的回合，所以 `runtime/stop_signal.py::StopSignal` 把停止做成可等待的事件，这四次等待都与它竞速（`guard`）：停止先到，就取消这次等待并等它清理完，回合以不可重试的 `CANCELLED` 结束（不发 `DONE`），server 经 `_drop_connection(graceful=False)` 连同它启动的进程一并结束（停止那一刻 server 持有什么无从知道，`config/read` 之后才停也要丢，否则一个活着的 server 缺着沙箱设置）；等待先完成就保留结果，停止在调用方的下一次检查生效，等待在停止之后失败的按停止报告；停止标志在下一个回合开始时清除，不带到别的回合。同目录的两个聊天共用一个 server：一个被停、另一个排在后面时，排队的照常跑完（`test_a_chat_that_waits_for_the_server_runs_once_the_chat_before_it_is_stopped_in_a_wait`）；排队中的回合被停则不向 server 发任何请求（`test_a_turn_stopped_while_it_waits_for_the_server_never_runs`）；每一步都慢（0.3 s）但正常的 server 不会被误停（`test_a_server_that_is_slow_in_every_wait_is_waited_for_and_nothing_stops_the_turn`）。脚本化 app server 测试（握手、登录、读配置、`thread/start`、`thread/resume`、`turn/start` 六种等待，各用一个对该请求从不回话、并起了一个 `sleep` 子进程的假 server）：停止后回合在 10 s 内以 `CANCELLED` 结束，server 与子进程都已不在，下一回合另起 server 照常完成。实测（真实 Codex 0.167.0 与 0.172.0，本机假模型 API，没有登录；宿主 MCP Server 是一个起不来的 `required` 程序，Codex 卡在 `thread/start`）：这个状态下 Codex 对 stdin 关闭与 SIGTERM 都不退出（等了 7～20 s），只有 SIGINT 让它在约 55 ms 内退出；其余状态（空闲、线程已开、回合进行中）三种都在约 52 ms 内退出。Codex 退出时不会结束它启动的 MCP Server，每个 MCP Server 还在自己的进程组里（`sleep` 的 pgid 等于它自己的 pid），`killpg` 够不着：只向进程组发信号时，MCP 子进程在 Codex 被结束后仍活着（ppid 为 1）。所以 `ManagedProcess` 停止时先用 psutil 列出后代，把 SIGTERM（宽限期后 SIGKILL）连同进程组一起发给它们。停止到回合结束的实测（各 1 次，两个版本结果一致）：MCP Server 遇 SIGTERM 即退出（`exec sleep 600`）0.060 s（0.172.0）与 0.073 s（0.167.0）；读 stdin 的（`exec cat`）0.065 s 与 0.068 s；忽略 SIGTERM 的（`trap '' TERM; exec sleep 600`）5.066 s 与 5.064 s，即 SIGTERM 宽限期后 SIGKILL，是这条路径的上界；三种情形的 MCP 子进程都已不在。`test_a_stop_while_a_required_mcp_server_starts_ends_the_turn_at_once_and_stops_the_server` 守第一种，两个版本都通过。SIGINT 先行可把上界缩到约 55 ms，但回合进行中被 SIGINT 结束的 rollout 是否完整没有验证，所以没有采用。
- **ACP 回合建立前的停止**：会话存在之前，`AcpRuntime` 要等 agent 三种请求，每一种都没有自己的超时，只受整个回合的 `timeout_seconds`（默认 300 s）约束：握手（`initialize`）、开会话（`session/new`，续接时 `session/resume` 或 `session/load`）、`safe` 下把会话放回会询问的模式。此时没有可 `session/cancel` 的提示，`_do_cancel` 在会话不存在时直接返回，停止什么也没做；agent 在 `session/new` 里不应答的脚本化实测（修复前）：`cancel()` 在 0.0 s 返回，回合在停止之后 12 s 仍被卡住，agent 一直活着。现在这三种等待都与 `runtime/stop_signal.py::StopSignal` 竞速（`guard`），停止先到，回合以不可重试的 `CANCELLED` 结束（不发 `DONE`），agent 连同它启动的全部进程一并结束（`_stop_agent(with_tools=True)`，经 `stalled_agent.end_agent`：SDK 把 agent 放在宿主自己的进程组里，只能沿进程树逐个结束）——停止那一刻 agent 手里有什么无从知道。回合被取消（宿主取消了任务）或超时在这些等待里，同样结束 agent，下一回合不会拿到一个没有起完的 agent（修复前它被留下，下一回合在它上面再开会话）。会话已开、提示还没发出时（宿主的前文与图片正在准备）停止到达，回合在发提示之前结束，agent 收不到提示。停止标志在下一个回合开始时清除，不带到别的回合。脚本化 agent 测试（`test_runtime_stop_before_session.py`，只用标准库，在 `initialize` 或 `session/new` 里不应答并起了一个 `sleep` 子进程）：停止后回合以 `CANCELLED` 结束，agent 与子进程都已不在，用时 0.27 s（`initialize`）与 0.06 s（`session/new`），各 1 次；下一回合在新 agent 上照常完成。真二进制测试（`test_real_acp_stop_before_session.py`，gemini 0.71.1、qwen 0.29.1，假模型）：agent 进程一出现就停止（此时握手还在途中）——修复前两者都无视停止，回合一直跑到模型答完，以 `DONE end_turn` 结束；现在 gemini 0.31 s、qwen 0.07 s（各 1 次）内以 `CANCELLED` 结束，模型一次没被问，agent 进程一个不留。真实 agent 在 `session/new` 里不应答没有单独测过（它们应答得太快，由脚本化 agent 覆盖）。
- **直连路由模式**：`force_external_agent` 参数允许前端绕过 LangChain Agent，直接将请求路由到指定外部 Agent，零 LLM 开销、零延迟的流式响应；**Server `forced_delegate` 在 RuntimePool 之前评估 `invoke_external_agent`**——判的是与模型发起的 `invoke_acp_agent_tool` 同一份有效策略（通道预设、已保存配置、Agent 自己的覆盖、请求覆盖），判之前先像普通回合那样重载它的组成；仅 `DENY` 立即 SSE error（不可绕过 Permission Engine），`ASK` 视作用户已确认（用户在输入框点名了这个 Agent，没有第二次审批可问），`ALLOW` 放行；拒因分远程连接、会话预设（只读）、策略三类，各给不同的处置指引
- **流式文本推送**：Server 的 `services/external_agents/delegation/stream.stream_direct_delegate`（由 `ExternalAgentsMixin._direct_delegate_stream` 调用）把 `pool.run_turn` 的 RuntimeEvent 实时转换为前端 SSE 事件：TEXT_DELTA → MESSAGE、REASONING_DELTA → REASONING、TOOL_START / TOOL_RESULT → TASKS_STEPS、USAGE_UPDATE → TOKEN_USAGE、其余见下。连接前发送 connecting 状态，结束时发送 completed / stopped / failed 状态步骤与 MESSAGE_END，提供全生命周期进度反馈；翻译层只依赖 harness 的 `DelegationPool` 协议
- **REASONING_DELTA 前端传递**：`invoke_acp_agent_tool` 工具将外部 Agent 的思维链（REASONING_DELTA）通过 `ToolProgressSink` 实时推送至前端，用户可看到外部 Agent 的推理过程
- **CLI Session 复用**：CLI 回合最先输出的一行 announce 会话（Claude `system/init` 的 `session_id`），`CliRuntime` 在收到 announce 的那一刻就记录（连同创建它的工作目录，`CliSessionRecord`）并写穿到宿主 `CliSessionStore`，所以回合中途被停止的会话照样能续接；记录只看 announce，不看回合结果。续接由 `claude.with_resume` 完成：Claude 追加 `--resume <id>`；id 必须是规范 UUID 形态才会被重放。Claude Code 按工作目录存放会话（v2.1.223 之前 `--resume <id>` 只在当前项目目录里查找 id），所以记录目录与本回合启动目录不同就不续接，改开新会话并发出 `session_workspace_changed`。**失效自愈**：续接的判据是 CLI 在 announce 之前、没有任何输出、以正退出码退出（它自己在说「不认识这个会话」），此时发出 `session_expired`，同一回合内改开新会话重跑一次；旧 id 在新会话 announce 之后才被替换，重试也失败则旧记录原样保留。被本运行时取消或超时杀掉的进程说明不了会话是否存在，记录保留。Claude 之外的 CLI 按配置原样启动、不续接。**Codex 的会话是 app server 的线程**：`runtime/codex/threads.ThreadBook` 记录 harness 会话对应的线程 id（连同创建它的工作目录，写穿到同一个 `CliSessionStore`）；同一个 server 进程里直接在已加载的线程上继续，新进程（或宿主重启）经 `thread/resume` 从 Codex 留在磁盘上的 rollout 续接，server 不认识这个线程（被删除或从未保留）时开新线程并发出 `session_expired`，记录的工作目录与本回合不同时开新线程并发出 `session_workspace_changed`。没有 `CliSessionStore` 时线程是临时的（`ephemeral`），不在用户自己的 Codex 历史里留下任何东西，`release_resident` 释放 server 后下一回合重新拉起它但不再认得上一个对话；有 store 时同一个对话继续（`test_real_codex_threads.py` 的 `test_a_conversation_continues_in_a_new_process_from_the_store`、`test_a_thread_the_server_does_not_know_starts_a_fresh_one_and_says_so`、`test_a_released_pool_starts_the_server_again_for_the_next_turn` 用真实二进制守这些行为）
- **Per-backend 并发串行化**：`RuntimePool.run_turn` 在全局 Semaphore 之外对同一 backend 增 per-backend `asyncio.Lock`，保证单后端实例（如 CliRuntime 的可变进程句柄）同时只跑一个 turn；`cancel()` 不取该锁（调用方在 turn 循环内取消，无死锁），不同 backend 仍可并行
- **超时/异常/放弃的进程清理**：`BaseRuntime.run_turn` 用 `aclosing` 包住回合生成器，超时、意外异常或消费方提前放弃都会让回合收尾并停掉外部进程；超时与异常再先 `cancel()` 后产出 ERROR 事件，这些路径上不留孤儿进程；宿主自己被强杀时没有这条链路，见「宿主被强杀后的清扫」
- **失败路径统一 ERROR**：一个失败的回合只以一个 ERROR 事件结束，不会被静默降级为 DONE 导致 delegate 误判成功：`AcpRuntime._do_run_turn` 在事件被消费到底之后的 prompt 失败会 re-raise，由 `run_turn` 转为 ERROR 并清理进程（消费方先关闭了回合则不同，见停止一节）；`CliRuntime` 在回合末用 `classify_failure` 给出分类后的 ERROR（CLI 已流式给出 ERROR 事件时不重复；CLI 已产出文本、没有 `result` 行却以非零码退出时记 warning 并按 DONE 结束；`result` 行报错时一律是 ERROR）
- **NDJSON 解析分层**：`turn_parser.TurnParser`（有状态、无 I/O）+ `parser.py`（各格式共享的事件构造），任何 CLI 输出形态都能只凭文本做单测
- **增量文本与工具事件**：Claude 以 `--include-partial-messages` 启动（仅 stream-json 输出），文本逐段到达，随后重复的完整消息按 API message id 去重；assistant 消息里的 `tool_use` 与 user 消息里的 `tool_result` 映射为 `TOOL_START`（含一行摘要）/ `TOOL_RESULT`；Claude 把子 Agent（`Agent` 工具启动的）的消息写进同一条流，并以启动它的那次调用的 id 标记（`parent_tool_use_id`），其工具调用与结果带 `parent_tool_call_id`，而它说的话（整条消息与流式增量）与它的错误提示都不属于主 Agent：不进回合的答案，不算回合的失败，其消息 id 也不干扰主 Agent 的流式去重（Claude 2.1.330 只把子 Agent 的工具调用与结果写进流，它的报告以启动它的那次调用的结果回到主 Agent，真二进制转录 `claude_sub_agent.ndjson` 与 `test_real_claude_sub_agent.py` 为证）
- **大输出行**：stdout 单行上限 16 MiB（一条工具结果可以是整个文件，asyncio 默认的 64 KiB 会让整回合失败）；stderr 只保留末尾 8 KiB 用于错误摘录
- **Delegate 元数据 TypedDict**：`DelegateUsage` / `DelegateMeta` 提供精确的类型提示
- **直连模式 Session 隔离**：基于 `chat_id` 生成独立 `session_id`，不同对话的外部 Agent 上下文互不干扰；用户直接指名的回合与模型调用工具的回合经 `types.delegation_session_id(agent, scope)` 取同一个 session id，对话从任一入口开始都能被另一入口续接
- **直连模式工具步骤**：外部 Agent 的每次工具调用是一个带 `tool_call_id` 的独立步骤（`delegation_<agent>_tool`，步骤文本为一行「agent: 工具 — 摘要」），对应的 TOOL_RESULT 更新同一步骤的状态（失败时带 CLI 原文的前 300 个字符），而不是覆盖上一个步骤；子 Agent 做的工具调用带 `parent_step_key`（启动它的那次调用的 `tool_call_id`，每次更新都重发），前端的步骤树把它们收在那一步之下，收集器随步骤持久化它，重载后仍是同一棵树；前端以这一行作标题，不再重复渲染
- **直连模式收尾与错误处理**：直连路径不重跑整个回合；`CANCELLED`（含用户停止、令牌被取消）只发出 CANCELLED 事件、不发完成状态，`DONE` 的 `stop_reason=max_turn_requests`（外部 Agent 到了自己的轮次上限）按「已停止」收尾而不是错误横幅，其余 ERROR 转成前端 error 事件并以 failed 状态步骤收尾。唯一的自动重来是 `CliRuntime` 对被 CLI 拒绝的续接在同一回合内改开新会话（见「CLI Session 复用」，用户看到一条只带标题的提示）；`invoke_acp_agent_tool` 工具路径另有一次整任务重跑，只在外部 Agent 进程崩溃（`PROCESS_CRASHED` 且 `retryable`）且尚未发起任何工具调用时发生（见「模型发起的委派自带时钟与重试」）

---

## 7. 不做的事情（避免过度设计）

| 不做 | 原因 |
|------|------|
| 容器化执行 | 不是 Sandbox，不需要 Docker 沙箱 |
| 15+ 后端 | ACP 与 CLI 两种后端已覆盖主流场景 |
| Transcript Hash Resume | ACP 协议已有 session resume |
| 流式消息缓冲 | 场景不需要 120ms 批量写入 |
| Config Watcher | 配置变更通过重启处理 |
| Cron 集成 | 不在 ACP 模块职责范围 |
| NCP 自研协议 | ACP 已是行业标准 |
| 三阶段执行 | plan/execute 在 Agent 层处理 |

---

## 8. 设计特性与已知局限

**设计特性**：

1. **入站与出站分包**：外部 Agent 委派（`toolkits/acp`）与 IDE 桥接（`agent/acp`）互不依赖，委派的演进不触及 IDE 桥接路径
2. **抽象层次稳定**：`RuntimeBackend` 统一 ACP 与 CLI 两种接入方式，扩展成本低
3. **生命周期完整**：run_turn + cancel + resume + close + get_info
4. **结构化错误**：错误码 + retryable + 详情字段
5. **事件模型克制**：8 种事件类型覆盖委托与观测需求
6. **安全默认**：环境清理、白名单、工作目录内 FS 回调
7. **边界清晰**：明确非目标列表，避免范围蔓延
8. **入站层职责单一**：桥接与翻译（`agent/acp`）与 Runtime 正交
9. **依赖面小**：标准库 + 可选依赖 `agent-client-protocol` + 可选 Node 工具链
10. **并发受控**：RuntimePool Semaphore
11. **框架/业务可替换**：RuntimeBackend、CliSessionStore 等 Protocol 注入点明确
12. **全链路取消，不留孤儿**：CancellationToken 通过 ContextVar 传播，用户取消 → `cancel_hook` 在一个轮询周期内触发 → pool.cancel() → backend.cancel() → 进程组终止（SIGTERM → 宽限 → SIGKILL），不依赖外部 Agent 是否还在输出（含提示词尚未被 CLI 读走的时候，见「委派取消传播」）；回合生成器由 aclosing 收尾，超时、异常与消费方提前放弃同样停掉存活进程；停止在宽限期内再被取消（事件循环关闭就是这样）时，所有停止阶梯（`ManagedProcess`、ACP 停滞 agent 经 `toolkits/code_execution/session/process_tree.py::kill_process_tree` 的有界停止、Node 工具链安装的 `toolchains/manager.py::_stop_group`）立即补发 SIGKILL，忽略 SIGTERM 的进程不留下，`kill_process_tree` 列后代与等幸存者也不占默认线程池，线程池忙或已关闭时停止照样发出；宿主自己被强杀时这条链路不存在，由下一次宿主启动清扫，见「宿主被强杀后的清扫」
13. **双层 Max Turns 安全护栏**：Layer 1（CLI 原生上限）让支持的 CLI 自行停止并如实报告，Layer 2（delegate_tool 工具调用计数）只兜底没有原生上限的后端
14. **Agent 能力描述**：description 注入 tool description，帮助 LLM 在多 Agent 场景下做出正确的委派决策
15. **MCP 注入能力守卫**：`supports_mcp` 在 `RuntimePool` 层统一校验，避免向不支持的 ACP 后端注入 MCP 导致 session 崩溃；直接调用 `CliRuntime` 与入站 ACP Server（`agent/acp`）的 host MCP 均显式告警，防御路径零静默降级；没有交出的 Server 一律以 `mcp_not_attached` 状态更新告知宿主

**已知局限**：
- 能不能逐条询问取决于 Agent 自己：Claude Code（`--permission-prompt-tool`）与 ACP Agent（`session/request_permission`，含 Gemini、Qwen）能问；Codex 经 app server 能问，但它只在动作超出只读沙箱时才发审批请求，是否去申请由模型决定（真实模型的表现没有验证）
- ACP 的拒绝没有携带理由的位置，人写的拒绝理由只有 Claude Code 收得到
- 宿主被强杀后，它启动的外部 Agent 要等下一个宿主启动时的清扫才会结束（见「宿主被强杀后的清扫」）：在此之前，回合中的 Agent 与它启动的后台程序继续运行；Windows 上没有这一步
- 会话续接与原生轮次上限只覆盖 Claude（Codex 的续接走线程）；其他 CLI 按配置原样启动
- 停止的宽限期内被取消时立即补发 SIGKILL，也截断了服从 SIGTERM 但收尾慢的 Agent：收尾要 1.5 s 的假 Agent，事件循环在停止开始 0.5 s 后关闭，被立即结束、收尾没做完（不补发 SIGKILL 时它在 3.4 s 内自行收尾完成）；换来的是忽略 SIGTERM 的 Agent 与脱离进程组的子进程不再留下（不补发时 2/2 留下，补发时 0/2）。没有再加宽限：宽限要在宿主关闭路径上多等、长度没有依据，立即 SIGKILL 的关闭时间有上界；Codex 的 rollout 被 SIGKILL 后能否 `thread/resume` 没有测过，没有证据说明截断会损坏数据，也没有证据说明宽限必要
- Windows 上形状与已认的两种 npm shim 有任何出入的文件（哪怕多一个空格、npm 另一个版本的写法）和不是 npm 写的 batch 文件一样按 batch 文件处理：参数含 `& | < > ^ %` 或换行的回合被拒（消息写明字符与办法：从 `.exe` 启动，或去掉这些字符），不会被悄悄改写；已认的 shim 是 npm 10.9 在 `windows-latest` 上写出的两种，别的 npm 版本写出的 shim 没有逐版本核对
- Windows 上停止一个回合是立即强制结束整棵进程树（`taskkill /F /T`），没有 SIGTERM 式的宽限期，Agent 没有收尾的机会；`taskkill` 在事件循环里同步运行，到它返回为止循环不转（在 `windows-latest` 上一棵含孙进程的树量到最长 0.026 s，进程更多的机器没有量）
- 根进程先于停止退出（包括 CLI 崩溃）时与停止之后，POSIX 上 `close()` 按会话结束它留下的后代（见「跨平台进程组清理」），够不着的只有自己另开会话的进程（`setsid`、守护进程化）：真实 Claude Code 2.1.334 的 Bash 工具把每个 shell 放在自己的会话里（sid 是 shell 自己的 pid，环境里没有宿主标记），回合进行中被停止时命令还在跑，`nohup … & sleep 300` 与 `setsid … & sleep 300` 停止后都是 0 个残留；命令已结束、shell 已退出后留下的 `nohup … &` 进程（ppid 为 1）在回合正常结束与 `close_all()` 之后仍在，下一次宿主启动的清扫也没有找到它（返回 0）[实测]，Codex、Gemini、Qwen 的这一场景没有测；Windows 上没有这一步（没有以 pid 命名的会话），根进程先退出后它的后代不会被结束，没有测
- 未经审批的写入只能事后告警：`safe` 下写类调用完成却没有宿主的许可时，运行时记 `acp_unapproved_write` 并发出 `unapproved_write` 事件，委派流里显示告警；写入已经落盘，宿主既不拦截，也不中止回合。看板的任务列不显示这条告警，只在对话的委派流里出现：直连委派与 `invoke_acp_agent` 工具的委派都把它显示为同一个告警色步骤 `delegation_<agent>_unapproved_write`，且不计入工具报告的错误数。
- OpenCode 的权限配置有三处边界：企业（`managed`）设置优先于宿主经 `OPENCODE_CONFIG_CONTENT` 写入的逐项询问，会覆盖它；项目级 MCP Server 不受它约束，启动时照常运行；`question` 禁用的效果没有在真二进制上验证。
- Kimi Code 的用户级允许规则（用户在 Kimi 自己的配置里为 `Bash` 写的 allow）会在宿主询问之前放行：宿主只能管它经 ACP 发来的请求。
- 登录态未知的 Agent：OpenCode 没有可读的凭据文件，应用只报告未知，不替它判断已登录；预检若被要求认证，仍判为未登录（`NOT_LOGGED_IN`）。
- 预检的探测会话：Agent 既不支持 `session/delete`，也不支持 `session/close` 时，探测会话可能留在 Agent 的存储里；探测用的临时目录（`myrm-acp-preflight-` 前缀）在收尾时删除。
- 没有实现旧式 `_meta['terminal-auth']` 的回落：Kimi Code 的 `command` 是脚本路径，登录命令由契约的 `login_args` 给出。
- Kimi Code 与 OpenCode 未在 Windows 上验证；OpenCode 会在进程的 HOME 下建出空的 `XDG_STATE_HOME`、`XDG_CACHE_HOME` 目录。

---

## 9. 可复现基准与可靠性自测

`benchmarks/bench_delegation.py` 回答外部 Agent 宿主的用户会问的两件事：宿主这一层给一次委派回合加了多少开销，一个委派会话经不经得起真实工作的折腾。被委派的是 `benchmarks/_delegation_stub_agent.py`：一个照脚本回话的 ACP Agent，没有模型，所以量到的每一毫秒都属于宿主自己的委派层，不是模型或 Agent 的。宿主一侧只用公开面 `myrm_agent_harness.api.delegation`，与应用接入走同样的调用。

```bash
cd myrm-agent-harness
uv run --extra acp python benchmarks/bench_delegation.py [--rounds 10] [--warm-turns 100] [--approvals 100]
```

输出 JSON：环境与负载均值、六项计时（样本数、中位数、p95、最小、最大）、五项自测的判决与观测值；自测有一项不过时退出码为 1。计时只报告、不设阈值，墙钟阈值在忙碌的机器上会误报。`tests/toolkits/acp/test_delegation_benchmark.py` 用小样本跑一遍，守报告的形状与五项自测的判决，基准因此不会悄悄烂掉。

**计时**（毫秒；macOS 26.5、arm64、12 核、Python 3.13、harness 0.1.0rc6；两次完整运行，负载均值 55 与 52。这台机器同时在跑别的会话，墙钟数字是上界，两次之间同一项的中位数最多差 15 倍（`approval_round_trip`））：

| 指标 | 含义 | 第 1 次 中位数 / p95 | 第 2 次 中位数 / p95 |
|------|------|------|------|
| `agent_floor` | 脚本 Agent 启动到答出 `initialize`（手写 JSON-RPC）：宿主代码还没起作用的时间 | 940 / 1974 | 948 / 2210 |
| `cold_turn` | 新池的第一个回合：启动、握手、建会话、发提示词、流式回答 | 1094 / 1843 | 1001 / 1929 |
| `cold_turn_host_cpu` | 同一个冷回合里宿主进程花的 CPU（Agent 的在另一个进程）；不随负载变，跨机器比较用这一项 | 7.1 / 262 | 7.1 / 304 |
| `warm_first_text` | 活会话上的后续回合，到第一段文字 | 5.6 / 21.0 | 0.86 / 2.9 |
| `warm_turn` | 同一回合到结束 | 7.5 / 27.3（最小 0.69） | 1.1 / 3.8（最小 0.46） |
| `approval_round_trip` | Agent 自己量的「请求许可到拿到答复」，经纪人立即决定（人的时间归宿主、不计） | 8.0 / 115（最小 0.89） | 0.54 / 3.9（最小 0.33） |

读法：冷启动的墙钟时间几乎全是 Agent 自己的启动（`agent_floor` 与 `cold_turn` 的差落在噪声里）。宿主一侧每个冷回合花约 6–7 ms CPU，另加每个宿主进程一次的 ACP SDK 导入：`cold_turn_host_cpu` 的 p95 与最大值就是各次运行的第一轮，单独量到 289 ms，之后各轮 6.2–7.5 ms。活会话上的一个后续回合，宿主层在不被抢占时的开销是零点几毫秒（最小值 0.46 – 0.69 ms），中位数的差别来自负载。

**五项自测**的分类参照 ADEMark 的第 C 轨道（C2–C6）。脚本 Agent 让故障发生在脚本选定的时刻，所以判决说的是宿主层有没有守住承诺，不是某个真 Agent 的表现；唯一按时间判的是「挂住」，界限远高于健康宿主所需，忙机器不会把判决弄红：

| 自测 | 判据 | 观测（第 2 次运行） |
|------|------|------|
| `message_delivery` | 回合进行中连发 3 条后续消息，每条恰好送达 Agent 一次，顺序不乱（宿主按 Agent 与工作目录串行排队，先到先服务） | 发 3 条、丢 0 条、顺序一致 |
| `loop_stall` | Agent 启动并流式输出的全程，宿主事件循环的最长停顿小于 2 s | 最长 10.2 ms，期间流出 20 个事件 |
| `agent_killed` | 回合中途 Agent 被 SIGKILL：回合以可重试的 `PROCESS_CRASHED` 结束，下一回合重新拉起 Agent 并带回会话历史 | 0.01 s 内以 `process_crashed`（可重试）结束；下一回合正常结束，历史在 |
| `network_cut` | Agent 的模型接口不通（脚本里是静默）：短于回合时限的静默被等过去、回合正常结束；超过时限的以 `TIMEOUT` 结束，下一回合照常 | 短静默等过；长静默 7.4 s 后以 `timeout` 结束；下一回合正常结束 |
| `host_restart` | 宿主在回合中途退出（回合被取消、池关闭），宿主的 `CliSessionStore` 保留记录：新池的下一回合经 `session/load` 接回会话，历史还在 | 接回，历史在，没有 `session_expired` |

**回合中途死掉的 Agent**：Agent 被杀或崩溃时，ACP 运行时把 SDK 抛出的 `ConnectionError` 报成可重试的 `PROCESS_CRASHED`，与 CLI、Codex 运行时在同一情形报的是同一个码；宿主靠 `retryable` 决定要不要给用户一个重试。分类见 §8 的「ACP 的失败分类」，`agent_killed` 用真进程守它。

**没有量、也没有发表的**：模型与真实 Agent 自己的时间（脚本 Agent 没有）、真实网络；与别家宿主的对比不发表。ADEMark 的真跑需要 Apple Silicon Mac 上专用的 macOS 用户 `ademark`、真实 API 额度与需要 root 的故障注入器，本仓内无法复现，所以没有拿出任何与它对比的数字。
