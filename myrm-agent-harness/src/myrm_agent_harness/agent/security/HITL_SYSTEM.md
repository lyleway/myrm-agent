# Human-in-the-Loop审批系统 - 技术文档

## 概述

基于LangGraph `interrupt()` 的统一Human-in-the-Loop审批系统，支持Web和IM双渠道，具备批量审批、重启安全和持久化白名单能力。

---

## 核心特性

### 1. 统一Interrupt机制
所有审批流程使用LangGraph原生`interrupt()`，确保：
- ✅ 重启安全（Checkpointer持久化状态）
- ✅ 标准化（符合LangChain HITL规范）
- ✅ 双渠道一致性（Web + IM共享同一逻辑）

### 2. 工具纠错与断点续传 (Tool-Error Clarification)
复用上述底层通道，当长链条任务中的任一工具抛出 `ToolClarificationError` 时，不再让大模型盲目重试，而是直接抛出 `action_type="tool_clarification"` 的挂起事件。
**用户体验**：
- 前端会弹出 JSON/文本表单卡片，明确告知错误原因（如：“查无此人”）。
- 用户补齐正确参数后，流程直接唤醒挂起的工具节点，带着最新参数无损恢复（Resume）并执行。
- 用户没有批准（拒绝）时，这次调用以该 `ToolClarificationError` 本身结束，与其他工具错误同一条路径经 `handle_execution_error` 回答给模型，不进入后置守卫。
- 保证了极高的长任务链可靠性，且不污染 Prompt History 缓存。

### 3. 批量审批
当Agent单轮调用多个需审批工具时，系统自动合并为一次`interrupt()`，用户一次性决策所有工具。

**实现机制**（两个 after_model 节点）：
- `ApprovalEvaluationMiddleware.aafter_model()` 在工具执行前批量评估所有`tool_calls`，分类为：auto_approved、auto_denied、pending_approval，把结果存进私有检查点状态键 `approval_evaluation`（同一次提交还带上 `approval_path_pins`，见下文「路径漂移防护」）
- `ToolApprovalMiddleware.aafter_model()` 只读取该结果，对pending_approval列表一次性调用`interrupt()`（同步）
- 分成两个节点是因为 LangGraph 在用户回答后把调用 `interrupt()` 的节点从第一行重跑；评估有副作用（审核模型调用、拒绝计数、限流），放在同一节点会跑两遍
- Resume时按顺序处理decisions数组：批准的调用以批准（或编辑后）的形态留在AIMessage.tool_calls；被拒绝的调用也留着，由一条ToolMessage(error)回答（带用户的理由；审批超时则写明无人回答），模型因此读得到拒绝的原因
- 所有拒绝的回答都由 `approval/refusal/answer.py::refusal_answer` 构造，并在 `additional_kwargs["error_category"]` 标出是谁拒绝的：`policy_denied`（策略拒绝）、`user_declined`（用户拒绝）、`approval_timeout`（审批超时）。流式层据此给出步骤标签和归因（策略拒绝归 owner，用户拒绝与超时不归咎任何一方），不会再把拒绝显示成「内置工具失败」

**用户体验**：
- 单工具：1次interrupt → 1次决策
- 3个工具：1次interrupt → 1次决策（而非3次打断）

### 3. 持久化 Allowlist
"Always Allow" 决策存储到数据库（`user_tool_allowlist` 表），跨重启、跨会话持久有效。

**四级粒度**（`AllowlistEntry`）：permission → tool → exact（args hash）→ **pattern**（shell glob，`command_pattern` 列）。

**Pattern 规则**（`command_allowlist_pattern.py`）：单段命令推导 `{token0} {token1} *`；复合 shell（`&&`/`|`/`;`/`&`/换行、重定向、命令替换、括号分组）永不写入、永不命中，按 shell 的词法读取，引号和注释里的符号不算，`2>&1`、`>/dev/null` 这类只合并或丢弃输出的重定向除外；DENY 仍优先于 allowlist。

**缓存机制**：
- Lazy-load（首次访问时从DB加载）
- Per-user lock（并发安全）
- TTL refresh（默认5分钟，确保多实例一致性）
- Opportunistic cleanup（ttl_seconds > 0时回收过期缓存）

### 4. 脚本操作数防篡改锁定（TOCTOU Defense）
在审批涉及外部脚本文件（如 `bash ./deploy.sh`、`python3 main.py`）的操作时，系统在中断发起时刻（TOC）自动解析物理规范路径并锚定文件内容的 SHA-256 摘要；在用户恢复批准（TOU）执行的瞬间，系统原子性重验文件真实哈希。若文件在审批停留期间被外部进程篡改、软链接偷换或覆盖，立即触发 `SCRIPT_OPERAND_DRIFT_REJECT` 并中断执行，杜绝「所审非所执」的 TOCTOU 安全漏洞。
- 自动禁用永久白名单（强制 `hide_allow_always=True`）
- 支持系统级包装命令（`nohup`、`sudo`、`time` 等）穿透
- 支持复合管道与子句切分（`cd ... && ...`）精准提取
- 最大支持 64MB 文件摘要计算，防御内存爆盘与拒绝服务攻击

### 5. 路径漂移防护（Path Pin）
批准的是「这些路径所指的文件」；而同一条消息里排在前面的调用可以把其中一个路径换成指向别处的链接（先 `ln -s .env notes.txt`，再 `file_read notes.txt`）。评估节点在判定的同一次提交里，把每个文件调用写下的路径与它们当时打开的文件记进私有状态键 `approval_path_pins`（`approval/evaluation/pins.py`，键为 tool_call id，先于本条消息里任何调用的执行，审批暂停与恢复之间保持不变）；执行前 `approval/path_pin_guard.py` 复核：写下的路径没变，而现在打开的文件不在记下的文件之内，就不执行，以策略拒绝答复模型并写审计 `PATH_MOVED_REJECT`，模型在下一条消息里重发，按新调用重新判定。人在卡片上改过路径、或钩子改写过参数的调用，写下的路径已不是判定的那一份，不受此约束。
- 边界：只覆盖同一条消息里由本框架自己的调用造成的变化；外部进程在判定与打开之间的竞争不在其内

---

## 数据结构

### InboundMessage扩展
```python
@dataclass(frozen=True, slots=True)
class InboundMessage:
    channel: str
    sender_id: str
    content: str
    resume_value: dict[str, object] | None = None  # Resume决策
    # ... other fields ...
```

### Interrupt Payload（LangChain标准）
```python
interrupt({
    "actionRequests": [  # 支持多工具
        {
            "action": "tool_name",
            "args": {...},
            "description": "reason",
            "reasonCode": "path_outside_zones",  # optional: only when the engine wrote the reason as it stands
            "reasonSubject": "/data/spec.md",  # optional: the path, file name, domain or shell finding the reason is about
            "command_spans": [{"startIndex": 0, "endIndex": 3}],  # optional, shell tools
            "command_span_risks": ["safe", "unknown"],  # parallel to command_spans
            "command_span_reasons": ["safe", "unknown_command"]  # parallel i18n reason codes
        }
    ],
    "reviewConfigs": [
        {"allowedDecisions": ["approve", "reject", "edit"]}
    ],
    "extensions": {
        "timeout": {"seconds": 300, "expiresAt": timestamp, "behavior": "deny"},
        "workspaceRoot": "/path/to/workspace",  # optional, shell approval context
        "approval": {
            "requestId": uuid,
            "sessionKey": "channel:chat_id",
            "batchSize": 3  # 批量时添加
        }
    }
})
```

### Resume Response（LangChain标准）
```python
{
    "decisions": [  # 数组，支持批量
        {
            "type": "approve" | "reject" | "edit",
            "args": {...},  # optional, for edit
            "feedback": "...",  # optional, for reject
            "extensions": {
                "allowAlways": bool | {"tool": bool, "args"?: bool, "pattern"?: bool}
            }
        }
    ]
}
```

### Shell 审批 Edit 安全门禁
用户 edit 决策修改 shell 命令时，harness 在 `apply_approval_decisions` 中二次调用 `classify_command_risk`：
- 命令文本未变 → 允许
- 变更后仍为 SAFE → 允许（如 `rm -rf /` → `ls`）
- 变更后为非 SAFE → 拒绝 edit，返回 ToolMessage，需 Agent 重新发起审批

### 无 UI 通道的自治上下文自动拒绝
以下执行上下文没有前端审批通道，遇到 ASK 决策时 `ToolApprovalMiddleware` 自动 deny，防止死锁：
- **Subagent**：`is_subagent=True` 且无 `subagent_task_id`
- **Shadow Agent**：`is_shadow_agent=True`（后台 idle 任务经 `restricted_shadow_context()` 设置）

Shadow Agent 场景由 `agent/background_worker/shadow_context.py` 提供执行层舱壁：封死 Python/Bash 执行与后台进程，写操作仅限技能边车路径。

---

## Web渠道流程

### 审批请求
```
Agent执行 → interrupt() → GraphInterrupt → SSE stream结束
→ Frontend收到tool_approval_request事件
→ 弹出ToolApprovalDialog（展示所有tools，支持批量分组；shell 工具展示终端命令 + pipeline span 高亮）
```

### 用户决策
```
用户操作UI（批量：收集所有决策） → 构造resume_value
→ POST /api/chat/agent-stream with resume_value
→ ChannelAgentExecutor: Command(resume=resume_value)
→ interrupt()返回decisions → 各工具执行或拒绝
```

---

## IM渠道流程

### 消息处理主流程
```
平台 → AgentRouter._consume_loop() → _handle_merged()
  → _prepare_execution_context(): 身份解析 + session 检查 + topic 验证；返回 `_RouterExecutionContext`（`router_models.py` 冻结类型），含策略变换后的执行用 InboundMessage（群聊：前缀剥离、context_messages 等）
  → _execute_prepared_context(): 注册 `_active_tasks`（asyncio.Task、CancellationToken、channel、chat_id、placeholder_id）+ `_setup_message_effects` + `_consume_executor_stream`（`router_stream.RouterStreamMixin`）+ `_deliver_agent_result`；`finally` 中 `_cleanup_effects`（当 `_pending_approvals` 中有 pending approval 时保留 `_active_tasks` 条目，确保数字快捷回复如 "1" 能被正确识别为审批命令）；占位符 id 写入 `_AgentTurnScratch`（`router_models.py`）供 `_handle_merged` 外层异常路径
```

- `RouterStreamMixin` / `RouterCommandsMixin` 所需宿主实例字段由 `routing/router_host.py` 中的 `RouterStreamHost`、`RouterCommandsHost`（`typing.Protocol`）描述。
- 流式占位符编辑间隔：`routing/router_constants.py` 中 `_MIN_PROGRESS_INTERVAL`、`_MIN_STREAM_INTERVAL`；是否跳过单次编辑由 `routing/router_stream_throttle.py` 中 `should_skip_throttled_placeholder_edit` 判定（`RouterStreamMixin._try_throttled_edit` 使用）。
- 会话级映射键（活跃任务、审批 message_id、`SessionGate.gate_key` 等）：`routing/router_keys.py` 的 `routing_session_key`（`channel` + peer；与按 `message_id` 的去重键不同）。
- 入站带语音附件时，`_handle_merged` 先 `transcribe_inbound` 再 `_prepare_execution_context`。
- 外层异常路径的 `send_error_reply` 使用 `exec_for_error`（转写成功后与 STT 后的 `msg` 一致，`prepare` 成功后为 `ctx.exec_msg`）；回合在 `_handle_merged` 返回时由 `SessionGate` 自行结束；`_execute_prepared_context` 把 `gate_key(ctx.exec_msg)` 与回合号登记在 `_ActiveTask`，卡死看门狗据此调用 `release_turn` 只释放那一个回合。

### 审批请求
```
Agent执行 → interrupt() → GraphInterrupt → stream结束
→ ProgressUpdate(quick_replies) 经 Router 发送为独立消息
→ _pending_approvals[session_key] 登记该审批请求（审批卡 message_id 用于后续编辑状态文案，ProgressUpdate.expiry 带等待时长与超时决定；到点由路由器续跑，见下）
→ _consume_executor_stream 检测 has_pending_approval，丢弃最终 OutboundMessage（避免在用户审批前发送中间结果）
```

### 用户决策（单工具与批量）
```
快捷回复或文本：/approve、/deny、1、2；批量：/batch a,d,a（与 parse_approval_command 一致）
→ Router._handle_approval_command()
→ 单条：resume_value = {"decisions": [{"type": "approve"|"reject"}]}；批量：decisions 与待审工具顺序一一对应
→ InboundMessage(resume_value=..., metadata 含 is_resume=True) 重新进入 SessionGate
```

无人应答时，路由器的 `PendingApprovals` 到点（`ApprovalTimeoutScheduler`）把审批卡改写为超时结果，并以同样方式提交一条续跑消息（`resume_value` 为调度器构造的超时决定，metadata 额外带 `approval_timed_out`），所以续跑是路由器里的普通回合，`/stop` 可以取消。续跑消息（人的答复与超时都一样）带上提问回合的智能体路由与智能体会话，会话键里的智能体维度因此与提问回合一致，续跑找到的是提问时建立的那条聊天；路由器只在话题上下文的智能体就是提问回合的智能体时才把它交给续跑，委派任务（在聊天的无智能体会话里跑）的续跑不带，提问后聊天换绑到别的智能体的也不带。

新输入到达同一智能体会话时，停在审批的那次运行被它接管（之后补发的答复不会被应用），所以路由器在这样的回合开始时同样结束该审批：卡改写为「已取消」的提示、计时结束，之后补发的答复只会被告知没有未决请求；同一聊天里其他智能体的审批不受影响。审批答复（`resume_value`）在 `SessionGate` 里不与文字合并，单独、先于同时排队的文字运行。

### Resume处理流程
```
execute_stream()检测is_resume=True
→ 正常执行身份解析和topic解析
→ _load_history_without_persist()（不持久化resume命令）
→ Command(resume=resume_value) → Agent继续执行
```

---

## 批量审批实现

### Backend（middlewares/approval/）

使用两个`aafter_model` hook实现批量审批：评估一次，再向用户发问。

```python
class ApprovalEvaluationMiddleware(AgentMiddleware):
    async def aafter_model(self, state, runtime):
        """评估节点：副作用（审核模型、拒绝计数、限流）只在这里发生一次"""
        target = resolve_approval_target(state, runtime)   # 最新带工具调用的AI消息 + 会话上下文
        if target is None:
            return None
        return {"approval_evaluation": await evaluate_target(target)}  # 私有检查点状态键，按AI消息id对应


class ToolApprovalMiddleware(AgentMiddleware):
    async def aafter_model(self, state, runtime):
        """发问节点：用户回答后会从第一行重跑，所以interrupt()之前只读"""
        evaluation = state["approval_evaluation"]            # 没有存档时才自己评估并告警
        pending = pending_calls(evaluation)
        if pending:
            payload, indices = build_interrupt_payload(pending, session_key)
            batch_response = interrupt(payload)
            revised_calls, messages, guidance = await apply_approval_decisions(...)
        return {"messages": [source_msg, *messages, *guidance], "approval_evaluation": None}
```

**设计特性**：
- 在工具执行前统一拦截（after_model时机）
- 同步调用`interrupt()`，确保异常正确传播
- 评估与发问分属两个节点：节点重跑不会重复评估，审核模型第二次改判不会推翻用户刚做的决定

### Frontend（ToolApprovalDialog.tsx）

**自动分组**：
```typescript
// 按batchId分组
const { batchGroups, singleRequests } = useMemo(() => {
    const batches: Map<string, ToolApprovalRequest[]> = new Map();
    const singles: ToolApprovalRequest[] = [];
    
    for (const req of queue) {
        if (req.batchId) {
            const group = batches.get(req.batchId) || [];
            group.push(req);
            batches.set(req.batchId, group);
        } else {
            singles.push(req);
        }
    }
    
    return { batchGroups, singleRequests };
}, [queue]);
```

**决策收集**：
```typescript
// 批量：收集所有决策后统一提交
const sortedRequests = batchRequests.sort((a, b) => 
    (a.batchIndex ?? 0) - (b.batchIndex ?? 0)
);
const decisions = sortedRequests.map((r) => {
    const dec = newDecisions.get(r.requestId)!;
    return {
        type: dec.type,
        args: dec.extra?.edited_args,
        feedback: dec.extra?.feedback,
        extensions: { allowAlways: dec.extra?.allow_always ?? false }
    };
});

const resumeValue = { decisions };
```

---

## 安全特性

### 5层权限评估
1. **PathPolicy** - 文件路径限制
2. **NetworkPolicy** - 域名白名单
3. **CapabilityFence** - 能力声明
4. **TaintTracking** - 数据流污染检测
5. **ToolApproval** - 人类审批

### 目录授权（path-ASK grant）
文件工具点名工作区与允许根之外的目录时，PathPolicy 返回 ASK，审批卡片提供「同时授予文件夹访问」勾选项：

- **一份计划**：`session_access.plan_directory_grants` 统一规划授权目录（每个目录一次；写入类工具为可读写，其余只读；规划的对象是调用可能打开的文件，即写下的路径，读取还包括写下的路径不存在时改开的那个写法，见 `SECURITY_SYSTEM.md`「纵深防御」的「判什么就打开什么」）。`build_interrupt_payload` 把计划放进动作请求的 `grantDirectories`（`[{path, writable, displayPath}]`），卡片只展示不推断；`path` 是服务端照它打开的文件夹原文，决议里只回传 `{path, writable}`，`displayPath` 是同一路径把不可见字符（Unicode `Cf` 类，如 U+202E）转义成 `\u{XXXX}` 的文本，卡片只显示它，因为路径里的方向控制符会让人读到别的文件夹名；`grantDirectories` 是客户端回传、服务端照它打开的数据，所以网关的出站脱敏（`myrm-agent-server/app/services/agent/streaming_support/outbound_scrub.py`）对它放行：脱敏会把 `/Users/x`、`/tmp/x` 改写成 `<HOME>`、`<ABS_PATH>`，改写过的文件夹授不到任何东西；放行限动作请求里的两个位置：`grantDirectories`，与这次调用的 `args`（`build_interrupt_payload` 已按 `redact_for_display` 遮蔽过其中的凭据；用户编辑后批准时整份 `args` 回传并取代这次调用的参数，shell 卡的命令高亮 `command_spans` 又按字符偏移指向 `args.command`，主机路径被改写会让回传的路径指向不存在的位置、让高亮错位），`args` 里的凭据仍被再遮蔽一次，动作请求的其余字符串与别的事件照常脱敏；用户批准并勾选时，`apply_approval_decisions` 按同一计划授权，与审批理由的语言无关。禁区目录与超出每会话 5 个授权根上限的目录不会被提供。
- **升级**：对已持有的只读根发起写入时，计划提供升级为可读写，授权后原地改为可写，不占名额；授权永远不会把可写根降为只读。
- **范围**：只有 `approve` 决议授权，`edit` 与 `reject` 不授权；「全部批准」不携带授权。
- **生效面**：授权根存放在本次运行的 `AccessGrants` 容器（`core.context_vars.access_grants_var`；运行入口 `open_access_grants` 打开一次，之后只原地修改，因为图的每个节点在复制的上下文里运行，重新绑定的 ContextVar 对后续节点不可见），权限引擎与沙箱执行器共用（执行器边界见 `EXECUTION_SYSTEM.md`「文件操作边界」）。容器分三层：`declared`（`PathPolicy.access_roots`，整个运行固定）、`session`（用户选择记住的目录，业务层在运行前也会预置）、`once`（见下）。
- **仅本次与本会话记住**：批准一次调用，就为这次调用点名的路径开一次门：`grant_paths_once` 把该调用会打开（点名的路径，读取还包括改开的那个写法）、且 PathPolicy 判为 ASK 的路径本身登记为 `once` 根（写入类工具为可读写，审计记 `PATH_OPENED_ONCE`），否则执行器会拒绝一个刚被人批准的调用；`once` 根在下一次模型响应到达 `ToolApprovalMiddleware.aafter_model` 时丢弃，不延续到后续调用。勾选「同时授予文件夹访问」才登记 `session` 根（记住）。`edit` 决议不开门（改写后的路径没有被人看过）；被拒绝的路径（禁区、锁定策略）与工作区内的路径不登记；bash 只认 `declared` 与 `session` 根，不认 `once` 根。
- **撤销的生效时机**：撤销（`PATCH session-access-roots`）改的是会话记录，不改正在进行的那次运行：运行入口打开的授权容器在这次运行里不会被撤销改动；下一次运行（含审批恢复）起跑时 `bootstrap_session_access_roots` 按会话记录重新预置，所以撤销自下一次运行起生效。
- **不提供的授权**：可写且包含危险根的目录（主目录、盘符根、`/`，经其子树可触达 `~/.ssh`）不会被提供，也不会被授权；同一目录的只读授权不受影响。计划与授权共用这条判断，卡片不会承诺一个勾选后被丢弃的文件夹。
- **锁定**：`PathPolicy.allow_directory_grants=False`（配置键 `pathPolicy.allowDirectoryGrants`）供需要把运行限制在工作区与声明根之内的宿主使用（如把执行范围钉在单一工作区的部署）：工作区与声明根之外的路径由引擎直接 DENY（没有任何审批能放宽它，所以不会弹出注定失败的询问），计划为空、授权被拒。
- **持久化与部署边界**：授权的持久化与部署边界（云卷、危险根）由业务层 `session_access_service` 负责：`is_directory_grant_allowed_for_deployment` 在轮次启动（`bootstrap_session_access_roots`）、拖拽授权（`POST session-access-roots`，被拒返回 403）与审批恢复（`apply_directory_resume_grant`）三处是同一道闸门——云卷部署下授权必须落在持久卷根或工作区之内，可写授权不得包含危险根。审批恢复授下的文件夹加在聊天已持有的文件夹之上，不取代它们（恢复请求的上下文起初没有文件夹，业务层先读聊天已存的授权根再授）。harness 在批准后对当次运行的授权不经过部署边界检查，该检查只约束业务层的持久化。
- **Git 钩子与配置**：文件工具（`file_write_tool`、`file_edit_tool`）向 `.git/hooks` 与 `.git/config`（含子模块 `.git/modules/**`）的写入、编辑，在所有渠道预设下一律 ASK（`is_executable_git_metadata_file`，由 `checks.py::check_path_policy` 的写入闸门给出，与受保护指令文件同一道）：它们决定用户下一次 `git commit` 会执行什么，注入的提示词不能在 agent 监督之外悄悄写入：YOLO 模式、auto-mode 的审核模型与白名单条目放行不了它（与受保护指令文件同属只能由人答复的写入，见下一节），卡片不提供「始终允许」，审批过期设为「允许」时含它的批次也按拒绝处理。读取不受影响。引擎判定的是模型写下的路径串，文件工具按原样打开它（`@file_NNN` 短 ID 只是界面标签，工具不解析，见 `SECURITY_SYSTEM.md`「纵深防御」），所以被问的路径就是被写入的路径。shell 命令改写钩子与配置不经这道 ASK：shell 一侧只识别对受保护指令文件的改写（`SECURITY_SYSTEM.md` 3.2.1），钩子与配置由沙箱的只读子路径挡住（`SandboxPolicy.read_only_subpaths`；Windows 的 AppContainer 尚不执行）。

### 审批理由的本地化
引擎只用英文写一次理由：它给模型与审计看，也是卡片拿不到码时显示的原文。会让人回答的七类判定（`ApprovalReasonCode`：路径在允许范围之外、写只读位置、写受保护指令文件、写 Git 钩子与配置、敏感文件、未列入名单的域名、需要确认的 shell 命令）同时带一个稳定的码和一个主体（路径、文件名、域名，或 shell 分析器的发现）：

- **码跟着文本走**：`approval_reason.py::CodedReason` 就是那段英文文本，另带 `code` 与 `subject`，所以所有读理由字符串的地方不变。加前缀、追加备注、`str()` 都得到普通字符串、丢掉码：卡片只给带着码的理由按码出文案，改写过的理由（审查员备注）与批处理自己写的理由（不可逆操作、自动模式暂停、污点等）仍显示原文，不会挂在一个不再描述它的码下。脚本审批阶段给路径 ASK 加的 `PTC ` 前缀是例外：`decide/policy.py::_narrow_by_path` 用原来的码与主体重建 `CodedReason`，所以卡片仍按码出文案；脚本里只能由人答复的路径则在这一层就是 DENY（固定文案，不上卡片）。拒绝（DENY）的理由不带码，它只去给模型。
- **码也决定谁能答复**：`approval_reason.py::HUMAN_ONLY_CODES`（写受保护指令文件、写 Git 钩子与配置、填写已保存登录）里的码只有人能答复，五个不经人的答复者都绕开它们：YOLO 分支把这类 ASK 挂起（审计 `YOLO_HUMAN_ONLY_BLOCKED`，理由原样，卡片与不开 YOLO 时相同）；auto-mode 的审核模型不看它们（`decide/hitl.py::review_before_asking`）；allowlist 阶段把它们列入不可越过的闸门，工具级与权限级条目都放行不了（审计：写受保护指令文件的码，`is_protected_instruction_write`，记 `PROTECTED_INSTRUCTION_ALLOWLIST_BLOCKED`，其余只能由人答复的码记 `HUMAN_ONLY_ALLOWLIST_BLOCKED`），待审批标注（`decide/pending.py::_annotate_human_only`）也据此隐藏「始终允许」，所以这条不依赖批次风险评估是否把 `.git` 路径列为受限路径；审批过期的计时器与客户端档位的自动批准读下一条的 `heldForPerson`。判据是 `is_human_only(reason)` 与 `is_protected_instruction_write(reason)`：读码不读文本，所以改写过、丢了码的理由不算；这条保证因此依赖引擎原样把理由交到这些阶段，由 `tests/agent/middlewares/approval/test_human_only_floor.py` 用真实引擎与真实阶段钉住。MCP 工具（引擎不认识它们的参数）点名这些文件时，路径阶段的路径地板（`path_rules._mcp_path_verdict`，任何参数名、任意嵌套都判）给出同一个带码的 ASK，所以以上各个答复者对它们同样绕开；`_allow_always.protected_instruction_file_target` 则在待审批标注与 `should_block_allow_always` 里独立再看一次文件参数里点名的受保护指令文件（一处判定、两处共用：只读工具不算写，文件参数的拼写取自 `FILE_ARG_KEYS`），所以即使一个调用没带码，卡片也不提供「始终允许」，选了也不会被记住。
- **卡片上的「只能由人答复」**：`build_interrupt_payload` 给每个只能由人答复的调用的审查配置（`reviewConfigs[i]`）加 `heldForPerson: true`：写受保护指令文件、写 Git 钩子与配置、填写已保存登录（`is_human_only`）、社交不可逆调用、破坏性调用；付款类不在其列（它的批准必须带动作摘要，自动答复者没有，应用答复时即被拒绝）。判定只在这一处（`_interrupt_payload._is_held_for_a_person`），其余读者只读标记、不重新推导：批次里有一个这样的调用，审批过期设为「允许」就被改为 `deny`（每个计时器只带决定、不带动作摘要，放行会让没人看过的调用通过）；Web 卡片的 Full-auto 档位不替人批准它（卡片照常出现，批准按钮可点）；看板运行停在这样的请求上时，任务带专门的阻塞原因（`PERSON_APPROVAL_NEEDED_BLOCK_REASON`：要用户自己处理，而不是去安全策略里放行）；浏览器扩展的 Side Panel 从不自动答复，用户的点击就是答复。
- **载荷**：`build_interrupt_payload` 在动作请求里附 `reasonCode` 与 `reasonSubject`；`description` 仍是英文原文，且是普通字符串。
- **渲染**：Web 卡片按 `toolApproval.reasons.<code>` 取中英文案并把主体填进句子；渠道卡片按 `approval_reason_<code>` 取渠道目录（en、zh-CN；繁体中文读 zh-CN，其他语言整张审批卡读英文）。没有码、码未知、目录里没有该码的句子时，显示 `description` 原文。shell 命令的发现是分析器写的英文短句，接在本地化的句子后面，所以这一类整句是中英混排；这样用户仍然知道命令为什么要确认。

### 脚本沙箱与脚本内的审批
`browser_execute_script_tool` 的脚本不在宿主进程里运行：`toolkits/browser/tools/script_runtime.py` 把它交给 Pydantic Monty 的 worker 子进程，脚本里的 `session` 只有 `interact` 与 `evaluate` 两个方法，拿不到浏览器会话、Playwright 页面或上下文，没有文件系统与网络，`import` 在运行前就被拒绝。绕过域名过滤与 HITL 守卫的特权接口因此不存在，也就没有需要扫描、需要单独批准的东西；脚本里的 `evaluate` 与单步调用一样，在挂了域名白名单的上下文里带着白名单的策略运行（`toolkits/browser/BROWSER_SYSTEM.md` §10「智能体自己的脚本」）。脚本的每一步在执行前也按其单步工具的权限判定（允许、询问、拒绝），拒绝或需要人工批准的步骤使脚本停止。隔离是解释器级（语言层）的，不是操作系统级的：worker 与宿主以同一用户运行。墙钟 60 秒、worker 的 CPU 时间 5 秒、内存 64 MB、输出 20000 字符都有上限，脚本提前结束时它还在进行的步骤被取消。

脚本里的每一步回到宿主后，走与单步调用同一条语义 HITL 通路（`semantic_dom_hitl._require_hitl_approval`）。脚本是一次调用，写在步骤发生之前，中途不能暂停等人，且中断会让脚本展开、恢复后前面的步骤又会重跑，所以在脚本的计划内（`user_control.in_plan()`）这条通路不调用 `interrupt()`：高风险步骤记一条 DENY 审计并抛 `ScriptApprovalRequiredError`。脚本即使捕获了这个异常，之后的每一步也都被拒绝（`ScriptSession.stopped_by`）；工具结果告诉模型前面的步骤已执行，这一步要放到脚本之外（`browser_interact_tool` 或 `browser_manage_tool`）由人审批，再重新取快照规划其余步骤。接管同理：人在脚本进行期间用过页面（`plan_is_stale`），下一步以 `UserTakeoverDuringScriptError` 停下。

### 三态决策模型
- **APPROVE**: 原样执行
- **EDIT**: 修改参数后执行
- **REJECT**: 拒绝并返回反馈给Agent

### Anti-retry机制
累计拒绝3次后，在ToolMessage中注入提示：
```
[System: 3 tool calls denied in this session. 
Do NOT retry denied tools. Explain to the user what you wanted to do 
and ask for permission or alternative instructions.]
```

### 速率限制
防止恶意用户发起大量审批请求（配置在`middlewares/approval/rate_limiter.py`）。

---

## 代码位置

| 组件 | 文件路径 |
|------|---------|
| 核心中间件 | `myrm_agent_harness/agent/middlewares/approval/` |
| Allowlist管理 | `myrm_agent_harness/agent/security/approval_flow.py` |
| 权限评估引擎 | `myrm_agent_harness/agent/security/engine.py`（顺序与各层判定）· `myrm_agent_harness/agent/security/command_rules.py`（命令承载权限的命令文本来源与目标提取、用户禁止清单、一行命令逐条判定的规则求值） |
| IM渠道路由 | `app/channels/routing/router.py` |
| Channel执行器 | `app/core/channel_bridge/agent_executor/` |
| Frontend UI | `myrm-agent-frontend/src/components/features/chat-window/approval/AllowAlwaysConfirmDialog.tsx` + `AllowlistSection.tsx` |
| DB持久化 | `app/database/allowlist_store.py` |

---

## 测试覆盖

| 测试类型 | 文件 | 覆盖范围 |
|---------|------|---------|
| Allowlist 单元 | `tests/agent/security/test_approval_flow.py` | permission / pattern glob `check()` |
| Pattern 推导 | `tests/agent/security/test_command_allowlist_pattern.py` | 复合检测、glob 匹配、parity 向量 |
| 命令模式规则 | `tests/agent/security/test_permission_engine_command_rules.py` | 规则集按命令逐条判定（链接命令、重定向、包装命令）、denylist、默认行为不变 |
| Middleware pattern | `tests/agent/middlewares/approval/test_approval_edge_cases.py` | pattern 存入、`evaluate_tool_batch` auto-approve |
| Allowlist REST | `myrm-agent/.../tests/api/security/test_allowlist_api.py` | list/delete `granularity=pattern` |
| LIVE Chrome E2E | `myrm-agent/.../tests/e2e/test_allowlist_pattern_live_chrome_e2e.py` | 真实模型 bash → pattern → Settings |
| SHPOIB attach replay | `myrm-agent/.../tests/api/agent/test_shpoib_hitl_attach_replay.py` | collector replay + hitl-probe（无 LLM） |
| Allowlist 并发 | `tests/agent/security/test_approval_flow_coverage.py` | 并发 / TTL / store 协议 |
| DB 持久化 | `myrm-agent/.../app/database/allowlist_store.py` + server 集成测 | `command_pattern` 列 UNIQUE |

---

## 系统能力总结

当前系统提供：
- ✅ 统一interrupt()机制（重启安全）
- ✅ 批量审批（Web + IM双渠道，多工具一次决策）
- ✅ 持久化Allowlist（跨重启有效）
- ✅ 双渠道完整支持（Web UI + IM批量命令）
- ✅ 完整安全防护（5层评估 + 审计日志）
- ✅ 审批超时三层守卫（前端倒计时 + 后端 WebUI 调度器 + 后端 Channel 调度器）
- ✅ 超时行为可配置（默认 deny，可改 allow；批次里有只能由人答复的调用、社交不可逆或破坏性调用时一律 deny），超时决策记录安全审计日志
- ✅ Hook 系统支持 HTTP webhook + auth 认证
- ✅ 生产级代码质量（类型安全、测试与静态检查）

**IM批量审批命令**：
```
/batch a,d,a     # 批准、拒绝、批准（3个工具）
/batch approve,reject,approve  # 等价完整写法
```

系统已达到**生产可用状态**，核心功能完整，架构清晰优雅。
