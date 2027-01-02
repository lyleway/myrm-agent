# services/kanban/task_runner/external/

看板任务交给外部 Agent（Claude Code、Codex、Gemini 等）执行的那一半：任务的原话像聊天里用户的一回合那样交给外部 Agent，中间没有 Myrm worker agent。`run.py` 是运行本身（`run_on_external_agent`，由 `KanbanTaskRunner.run` 在 `task.external_agent` 非空时调用）；`gate.py` 按用户已保存的安全策略判断这个任务能不能交给该 Agent；`fold.py` 把一回合的前端事件折成收尾答复、用量、错误与进度行；`permissions.py` 的 `UnansweredWatch` 在无人应答的权限请求上结束这一回合；`outcome.py` 判定这一回合对任务意味着什么；`prompt.py` 给任务上下文补上「怎样收尾」。每一部分各有单测钉住。上级 SSOT：`../_ARCH.md`。

## 与 worker 路径的区别

- **同一套委派机制，不是第二套**：策略闸门（`direct_turn_denial`）、运行时池（`build_runtime_pool`）、单回合流（`stream_direct_delegate`）、逐条审批（`ChatPermissionBroker`）与聊天里直接对一个外部 Agent 说话是同一份代码。看板任务没有聊天可说明 Agent 在做什么：审批记录固定 `chat_id=NULL`、`task_id=task.task_id`，并绑定当前活动运行与原请求摘要；审批卡带任务标题作为 `subject`。
- **不走 worker 的强制 YOLO**：worker 的 YOLO 兜底是为了 Myrm worker 不在审批上停下；外部 Agent 的每条请求由人逐条决定：任务运行时没人在看，所以 Agent 默认以 `safe` 运行，设置里给它的 `allow_all` 只在用户亲自坐在其中的聊天里生效，不带进任务；沿用它会让无人值守的任务不经审批动手，那是产品层面的放宽，不是实现细节。唯一的放行来自这张任务自己：人在创建这张任务时选了完全自主（`KanbanTask.external_permission_mode` 为 `allow_all`），`run._asking_unless_allowed` 只把这一档交给任务点名的那个 Agent，其余 Agent 仍是 `safe`；分解出的子任务、赛马车道与模型写的任务不继承（不带这一档创建，默认 `safe`），换一个外部 Agent 或交还 worker 时退回 `safe`（`KanbanTask.set_external_agent`），已有的任务行没有这一列的值，由库的默认值 `safe` 接住。写入这一档与指定外部 Agent 走同一道 `require_host_trust`。策略闸门按看板通道的策略判断，只有 deny 才拦：任务上写了这个 Agent 本身就是用户的许可。
- **无人应答不放行**：`safe` 的任务运行时没人在看，`UnansweredWatch` 在第一条无人应答（`DECISION_TTL_SECONDS` 到期）的请求上结束这一回合，任务以 HUMAN 阻塞交给人（`UNANSWERED_REQUEST_BLOCK_REASON`），不让 Agent 在被拒后换个办法继续；Agent 的会话保留，用户答复后下一次运行接着上一段对话。
- **没有完成闸门与目标模式**：外部 Agent 没有 `kanban_complete` 可调，它收尾的话就是任务结果（`prompt.py` 要求它以简短总结收尾；失败信息写入任务前经 `redact_sensitive_text` 脱敏并限长，因为 CLI 可能回显收到的内容）；`goal_mode` 与 `external_agent` 互斥（`task_ops._checked_external_agent`）。
- **只有用户能解决的才阻塞**：没人答复、未登录、未安装、被安全策略拒绝（`SIGN_IN_NEEDED_BLOCK_REASON` / `UNAVAILABLE_BLOCK_REASON` / `DENIED_BLOCK_REASON`）都是 HUMAN 阻塞，不计失败次数、不重试（重试会停在同一处）；其余失败走派发器的重试流水线。句子是固定英文，写在 `shared/config/kanban_blocked_reasons.json`，前端译成界面语言，一致性由 `tests/services/kanban/test_blocked_reason_contract.py` 守护。
- **多仓任务交给打不开其他仓库的 Agent 时不开工**：任务横跨多个仓库时，`run_on_external_agent` 把其余仓库作为 `roots` 交给 Agent；该 Agent 的 CLI 没有交目录的办法（或 ACP agent 没声明 `additionalDirectories`，或契约标了 `roots_at_create_only`，如 Kimi Code）时，委派流里会出现 `roots_not_attached` 状态步骤，`TurnFold.roots_withheld` 记下它，`external_outcome(..., spans_repos=True)` 据此把任务阻塞给人（`REPOS_NOT_OPENED_BLOCK_REASON`，写在同一张共享句子表里），而不是让 Agent 只改一个仓库就交差。它排在错误、无人应答与取消之后，「没有答复」之前；单仓任务看到同一个状态步骤不受影响（Agent 本来就只在主工作文件夹里工作）。
- **会话跟着任务**：Agent 的 CLI 会话 id 存在任务行的 `external_cli_sessions` 上（`TaskCliSessionStore`），被阻塞或失败后重新运行接着同一段对话；运行时池属于这次运行，随运行关闭（`close_runtime_pool_bounded`）。
- **用量入库**：一回合的 token 用量经 `task_runner/usage.py::record_run_usage` 放到库里的任务上，由派发器收口时记入运行记录；外部 Agent 不报费用，`cost_usd` 为空。
- **4 小时信封**：外部 Agent 自己限制每一回合，任务整体的上限是 4 小时（`runner._EXTERNAL_TASK_TIMEOUT_SECONDS`），任务自设的 `max_runtime_seconds` 优先；外部 Agent 的任务不需要 provider 或默认模型（`dispatch_gate.task_dispatchable`），只用 CLI 订阅的用户不必先配模型。
