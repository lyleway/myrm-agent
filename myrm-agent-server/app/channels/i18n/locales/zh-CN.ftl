web_continue_chat = 在浏览器继续
no_active_task_to_stop = ℹ 当前没有正在执行的任务。
execution_stopped =  任务已停止。
execution_stopped_background_running = 任务已停止。后台仍在运行：`{ $task_ids }`。再发送一次 /stop 可停止后台任务。
delegation_stopped = 已停止后台任务 `{ $task_ids }`。
placeholder_stopped =  任务已停止。
no_pending_approval = ℹ 没有待审批的请求。
approval_processing =  正在处理审批...
approval_always_processing =  正在处理审批并加入永久允许列表...
approval_denial_processing =  正在处理拒绝...
approval_denial_with_reason_processing =  正在处理拒绝，理由已转达："{ $reason }"
approval_batch_processing =  正在处理 { $approve_count } 个批准、{ $reject_count } 个拒绝...
approval_batch_processing_always =  正在处理 { $approve_count } 个批准（含 { $always_count } 个永久）、{ $reject_count } 个拒绝...
approval_always_group_note = ℹ 仅批准这一次：永久允许只有在私聊里作答才会保存。
approval_reaction_hint = 👍 允许一次  ·  ♾️ 永久允许  ·  👎 拒绝
approval_reaction_hint_group = 👍 允许一次  ·  👎 拒绝
approval_already_handled = ℹ 该审批已超时或已在其他地方处理，无需操作。
approval_session_gone = ℹ 该审批已无法生效：它所属的会话已不存在，暂停的任务无法继续。请重新发起。
approval_timeout_approved = ⏱ 审批已超时，已自动批准。
approval_timeout_denied = ⏱ 审批已超时，已自动拒绝。
approval_superseded = ℹ 收到了新消息，这条审批请求已作废，工具没有执行。如仍需要，请重新发起。
approval_request = { $tools } 需要审批：{ $reason }
approval_request_no_reason = { $tools } 需要审批
approval_timeout_line_deny = ⏱ 超时：{ $seconds } 秒（自动拒绝）
approval_timeout_line_allow = ⏱ 超时：{ $seconds } 秒（自动批准）
approval_security_recommends_denial = ⚠️ [安全审查建议拒绝]
approval_reason_path_outside_zones = 这一步操作要访问本会话可用文件夹之外的位置：{ $subject }
approval_reason_path_read_only = 这一步操作要修改只读位置：{ $subject }
approval_reason_protected_instruction_write = 这一步操作要修改会影响 Agent 行为的指令文件：{ $subject }
approval_reason_git_metadata_write = 这一步操作要修改 Git 设置，这些设置之后可能自动执行命令：{ $subject }
approval_reason_sensitive_file = 该文件可能包含隐私信息：{ $subject }
approval_reason_domain_requires_approval = 该域名不在已允许的名单中：{ $subject }
approval_reason_shell_threat = 这条命令需要确认后才会运行：{ $subject }
approval_reason_credential_fill = 这一步会把已保存的登录凭据填入输入框：{ $subject }
approval_button_approve = ✅ 批准
approval_button_deny = ❌ 拒绝
approval_button_approve_all = ✅ 全部批准
approval_button_deny_all = ❌ 全部拒绝
approval_button_batch = 📋 逐项处理
permission_denied =  权限不足：`/{ $cmd }` 需要管理员权限。
usage_steer = 用法：`/steer <新指令>`
steering_applied = 指令已应用：_{ $preview }_
steer_requester_only = 只有发起本次运行的人才能调整它。
steering_unread =
    本次运行在读到你的指令之前就结束了，该指令未被应用。如仍需要，请重新发送：
    { $instructions }
usage_queue = 用法：`/queue <任务描述>`
queue_queued = 已排队，将在当前任务完成后执行。
queue_immediate = 当前没有运行中的任务 — 立即执行。
delegation_task_missing = ⚠️ 请在委派指令后附带具体任务内容，例如：`/delegate 调研行业竞品并生成PPT`
delegation_steering_injected = 🎯 已将补充指引动态注入后台任务 `[{ $task_id }]`
delegation_quota_reached = ⚠️ 当前已有 { $limit } 个后台长任务正在执行中，请等待上一任务完成后再提交委派。
delegation_receipt =
    📋 **已收到异步任务委派** `[{ $task_id }]`

    💡 **任务内容**：{ $prompt }
    ⏳ **状态**：后台沙箱自主接管中，您可以放心退出聊天，执行完成后将自动把结果发到这里。如果某一步需要您批准，会在这里询问您。
    { "*" }(提示：中途可直接发送消息为任务补充指引，发送 /stop 可取消任务)*
delegation_done = ✅ **后台任务已完成** `[{ $task_id }]` · 用时 { $duration }
delegation_failed = ❌ **后台任务失败** `[{ $task_id }]` · 运行 { $duration } 后中止
delegation_timed_out = ⏱ **后台任务已中止** `[{ $task_id }]` · 运行超过 { $minutes } 分钟的时限。
delegation_interrupted = ⚠️ **后台任务被中断** `[{ $task_id }]` · 服务重启，任务没能完成。请重新发送这个请求。
delegation_no_output = 任务已结束，但没有产出文字结果。
delegation_duration_minutes = { $minutes } 分 { $seconds } 秒
delegation_duration_seconds = { $seconds } 秒
goal_system_not_configured =  当前环境未配置目标系统。
goal_management_not_available = 目标管理不可用。
agent_is_running_goal = Agent 正在运行 — 请在运行中使用 /goal status、/goal pause 或 /goal clear。设置新目标前请先使用 /stop 停止 Agent。
usage_goal = 用法：`/goal <你的目标>`
goal_set =
    目标已设定：**{ $goal }**
    Agent 现在将开始工作。
goal_queued =
    目标已排队：**{ $goal }**
    当前目标完成后将自动开始执行。
goal_active_exists =
    已有活动目标：**{ $objective }**
    请先使用 `/goal clear`，或使用 `/goal status` 查看进度。
no_goal_is_set = 当前没有设定目标。请使用 `/goal <目标>` 来设定。
no_active_goal_to_pause = 没有可以暂停的活动目标。
no_active_goal_session = 未找到活动的目标会话。
no_active_goal_subgoals = 没有可以管理子目标的活动目标。
goal_paused =
    目标已暂停：**{ $objective }**
    使用 `/goal resume` 继续。
goal_wait =
    目标等待中：**{ $objective }**
    原因：{ $reason }
    使用 `/goal unwait` 恢复。
goal_unwait = 目标已从等待恢复：**{ $objective }**
goal_not_waiting = 目标未处于等待状态。
goal_resumed = 目标已恢复：**{ $objective }**
goal_cleared = 目标已清除：**{ $objective }**
goal_cannot_resume = 无法恢复处于「{ $status }」状态的目标。
goal_resume_stopping = 目标还在收尾上一步，请稍后再发送 `/goal resume`。
goal_budget_set = 当前目标预算已设为 **{ $max_turns } 轮**。
goal_status_queued = 排队中
goal_status_label = 运行中
goal_status_paused = 已暂停
goal_status_pending_approval = 待审批
goal_status_budget_limited = 预算受限
goal_status_wait = 等待中
goal_status_complete = 已完成
goal_status_cancelled = 已取消
goal_status_needs_review = 需人工审核
goal_status_header = **目标：** { $objective }
goal_status_line = **状态：** { $status }
goal_budget_tokens = Token：{ $used }/{ $max }
goal_budget_turns = 轮数：{ $used }/{ $max }
goal_budget_header = **预算：** { $parts }
usage_subgoal_add = 用法：`/subgoal add <文本>`
subgoal_added = 已添加子目标：**{ $text }**
no_subgoals_defined = 当前目标没有定义子目标。
current_subgoals = **当前子目标：**
usage_subgoal_remove = 用法：`/subgoal remove <索引>`
subgoal_removed = 已移除子目标：**{ $text }**
subgoal_index_out_of_range = 子目标索引 { $index } 超出范围。
cleared_subgoals = 已清除 { $count } 个子目标。
no_active_goal_constraint = 未找到目标。请先使用 `/goal <目标>` 设定一个目标。
no_constraints_set = 当前目标未设置约束。
goal_constraint_added = 约束已添加：**{ $constraint }**
goal_constraints_cleared = 已清除所有约束。
goal_status_constraints = **约束：** { $items }
goal_status_criteria = **验收标准：** { $items }
goal_status_subgoals = **子目标：** { $items }
no_goal_to_resume = 没有可以恢复的目标。
no_goal_to_clear = 没有可以清除的目标。
no_active_goal_to_clear = 没有可以清除的活动目标。
no_active_goal_set_first = 没有活动目标。请先使用 `/goal <目标>` 设定一个目标。
no_active_goal_budget = 没有可以设置预算的活动目标。
usage_goal_budget = 用法：`/goal budget <最大轮数>` — 例如 `/goal budget 10`
budget_at_least_one = 预算必须至少为 1。
invalid_budget = 无效的预算值。请使用数字，例如 `/goal budget 10`
background_tasks_not_available = 后台任务不可用。
usage_btw = 用法：`/btw <任务>` | `/btw list` | `/btw cancel <id>` | `/btw steer <id> <指令>`
background_none = 没有后台任务。
background_header = **后台任务**
background_cancel_usage = 用法：`/btw cancel <task_id>`
background_steer_usage = 用法：`/btw steer <task_id> <指令>`
background_cancelled = 任务 `{ $task_id }` 已取消。
background_not_found = 任务 `{ $task_id }` 未找到或已结束。
background_steer_ok = 已向 `{ $task_id }` 应用指令。
background_steer_fail = 任务 `{ $task_id }` 未找到或已结束。
background_started =
    后台任务已启动：`{ $task_id }`
    完成后将通知你。
background_completed =
    ✅ 后台任务完成："{ $title }"
    { $result }
background_failed =
    ❌ 后台任务失败："{ $title }"
    { $result }
background_blocked =
    ⚠️ 后台任务已阻塞："{ $title }"
    { $result }
background_blocked_voice_hint = 它已暂停，需要你处理，原因见聊天消息。
background_pending_review =
    ⏳ 后台任务等待你的审批："{ $title }"
    { $result }
background_rejected =
    ↩️ 后台任务被驳回，将重新处理："{ $title }"
    { $result }
blocked_reason_parent_merge_failed = 前置任务的改动合并失败，请先处理，再继续
blocked_reason_workdir_too_broad = 工作文件夹范围过大，请改选更具体的文件夹，再继续。
blocked_reason_approval_needed = 有操作需要审批，但任务在无人值守时运行。请先在安全策略中允许该操作，再继续。
blocked_reason_person_approval_needed = 这一步只能由你本人批准，但任务在无人值守时运行。请先自己处理这一步，再继续。
blocked_reason_takeover_needed = 浏览器里有一步需要人来完成（比如登录或验证码），但任务在无人值守时运行。请先自己在浏览器里完成这一步，再继续。
blocked_reason_external_agent_unanswered = 外部 Agent 请求了权限，但没有人及时回应。你能回应时请继续任务，它会从停下的地方接着做。
blocked_reason_external_agent_sign_in_needed = 外部 Agent 需要你先登录，但任务在无人值守时运行。请先在它的设置里完成登录，再继续。
blocked_reason_external_agent_unavailable = 这里用不了该外部 Agent。请先检查它的设置，再继续。
blocked_reason_external_agent_denied = 安全策略不允许任务使用这个外部 Agent。请先在安全策略中允许，再继续。
blocked_reason_external_agent_repos_not_opened = 这个外部 Agent 打不开任务的其他仓库。请先换一个 Agent，再继续。
bash_bg_finish_title = 后台任务已完成
bash_bg_finish_success =
    后台任务已完成 (pid={ $pid })。
    命令：{ $command }
bash_bg_finish_with_error =
    后台任务异常结束：{ $error_category } (pid={ $pid }, status={ $status }, exit_code={ $exit_code })。
    命令：{ $command }
bash_bg_finish_generic =
    后台任务 { $status } (pid={ $pid }, exit_code={ $exit_code })。
    命令：{ $command }
goal_stream_failed_title = 目标需人工审查
goal_stream_failed_message =
    自主任务意外停止，请在目标面板查看并继续。
goal_usage_limit_wait_title = 目标已暂停，等待额度恢复
goal_usage_limit_wait_message =
    额度恢复后将自动继续，无需任何操作。
goal_usage_limit_resumed_title = 目标已继续
goal_usage_limit_resumed_message =
    额度已恢复，目标正在继续执行。
goal_usage_limit_paused_title = 目标因额度用尽而暂停
goal_usage_limit_paused_message =
    额度需要很长时间才会恢复。准备好后可在目标面板中手动继续。
airbag_rolled_back_title = 改动已撤销
airbag_rolled_back_message =
    工作区文件已恢复到目标开始前的状态。
cron_notice_title = 提醒：{ $job_name }
cron_notice_failed_title = 定时任务执行失败：{ $job_name }
cron_notice_interrupted_title = 定时任务被中断：{ $job_name }
cron_notice_paused_title = 定时任务已暂停：{ $job_name }
cron_notice_expired_message =
    已到结束时间，已自动暂停。
cron_notice_max_fires_message =
    已执行 { $max_fires } 次，达到执行次数上限，已自动暂停。
cron_notice_failure_message =
    遇到无法自行恢复的问题，已自动暂停。请在执行记录中查看原因，处理后再恢复。
cron_notice_interrupted_message =
    运行期间应用停止了，这次执行没有完成。
cron_system_job_heartbeat = Agent 自动巡检
new_session_started =  新对话已开始，下一条消息将开启新会话。
new_session_failed =  无法开启新对话，请再发送一次 /new 重试。
compact_not_configured = ℹ 未配置压缩功能。
compact_success =  上下文已压缩：{ $message_count } 条消息已摘要，约节省 { $tokens_saved } tokens。{ $topic_hint }
compact_topic_hint = （聚焦主题：{ $topic }）
compact_skipped_nothing = ℹ 暂时无需压缩。
compact_skipped_busy = ℹ 这个会话正在压缩中。
compact_skipped_paused = ℹ 压缩暂时停用，请稍后再试。
compact_failed =  压缩失败，请稍后再试。
retry_not_configured = ℹ 未配置重试功能。
retry_nothing = ℹ 没有可重试的内容。
retry_failed = ℹ 重试失败。
retry_failed_error =  重试失败：{ $error }
retry_reverted = ↩ 重试前已还原 { $count } 个文件。
retry_files_not_revertible = ↩ 重试前有 { $count } 个文件变更无法自动还原（文件过大或缓冲区已满）。
undo_not_configured = ℹ 未配置撤销功能。
undo_nothing = ℹ 没有可撤销的内容。
undo_failed = ℹ 撤销失败。
undo_failed_error =  撤销失败：{ $error }
undo_success = ↩ 已撤销：移除了 { $count } 条消息。
undo_reverted = ↩ 已还原 { $count } 个文件。
undo_files_not_revertible = ↩ 有 { $count } 个文件变更无法自动还原（文件过大或缓冲区已满）。
topic_not_configured = ℹ 未配置话题管理。
topic_search_agent_rejected =
    搜索类智能体不能绑定到渠道。
    请绑定 General 智能体；轻量搜索请使用 Web Fast 模式。
topic_bound =
     { $scope } 已绑定{ $agent_label }{ $workspace_label }{ $identity_label }。
    使用 /unbind 解除绑定。
topic_identity_only = （身份：{ $name }）
topic_identity_revoked = （身份已冻结，走默认智能体）
followup_receipt_done = ✅ 已完成，用时{ $elapsed }——如需调整请直接在本串回复。[AI 主动跟进]
followup_stall_nudge = 👋 来跟进一下——这个串安静很久了还有未办事项。{ $mention }直接回复我来接手。[AI 主动跟进]
topic_workspace_only = （工作目录：{ $workspace }）
topic_workspace_unavailable =  工作目录绑定失败：{ $error }
topic_status_workspace = 工作目录：{ $workspace }
topic_status_workspace_default = 工作目录：默认
topic_unbound =  { $scope } 已解除绑定。
topic_no_binding = ℹ 此 { $scope } 没有绑定。
topic_status =
     { $scope } 状态
    { $agent_label }
    { $workspace_label }{ $identity_label }
    状态：{ $status }{ $bound_label }
topic_no_binding_defaults =  此 { $scope } 无绑定（使用默认配置）。
topic_command_failed =  { $scope } 命令失败：{ $error }
topic_scope_topic = 话题
topic_scope_channel = 频道
topic_agent_switched = （智能体：{ $from_agent } → { $to_agent }）
topic_agent_only = （智能体：{ $agent_id }）
topic_status_agent = 智能体：{ $agent_id }
topic_status_agent_default = 智能体：默认
topic_status_bound_at =
    
    绑定时间：{ $bound_at }
topic_status_enabled = 已启用
topic_status_disabled = 已禁用
yolo_off =  YOLO 模式 **关闭** — 工具调用需要审批
yolo_on_expires =  YOLO 模式 **开启** — { $seconds } 秒后过期
yolo_off_expired =  YOLO 模式 **关闭**（已过期）
yolo_on_no_expiration =  YOLO 模式 **开启**（无过期时间）
yolo_disabled =  YOLO 模式 **已关闭** — 工具审批已恢复
yolo_activated =
     { "**" }YOLO 模式已激活** — 所有工具调用将自动批准
    
     { "**" }警告**：这将绕过所有安全检查，请谨慎使用！
yolo_activated_timeout =
     { "**" }YOLO 模式已激活** — { $timeout } 秒后过期
    
     { "**" }警告**：所有工具调用将自动批准，请谨慎使用！
yolo_already_off = ℹ YOLO 模式已经是关闭状态
yolo_invalid =  无效的 YOLO 操作。用法：/yolo [on|off|toggle|status]
yolo_invalid_usage =  无效的 /yolo 命令。用法：`/yolo [on|off|toggle|status] [timeout_seconds]`
personality_header =  **可用个性风格**：
personality_list_fallback =  可用风格：
personality_current =
    
    
     当前会话风格：**{ $style }**
personality_reset =  个性已重置为 **Professional**（默认）
personality_activated =
    { $emoji } **{ $name }** 已激活！
    
    { $description }
personality_set =  个性已设为 **{ $style }**
personality_invalid =  无效风格「{ $style }」。使用 `/personality list` 查看可用选项。
status_header = **会话状态**
status_session = • **会话：** `{ $session_id }`
status_title = • **标题：** { $title }
status_created = • **创建时间：** { $created_at }
status_last_activity = • **最后活动：** { $last_activity }
status_model = • **模型：** { $model_name }
status_tokens = • **Token：** { $total_tokens }
status_cost = • **费用：** ${ $total_usd }
status_calls = • **调用次数：** { $total_calls }
status_no_session = • 没有活动会话
status_budget_header = 📊 **渠道预算**
status_budget_today = • 今日：${ $today_cost } / ${ $daily_limit }（{ $usage_pct }%）
status_agent_running = • **Agent：** 运行中
status_agent_idle = • **Agent：** 空闲
status_queued = • **排队：** { $count }
status_yolo_on = • **YOLO：** 开启
status_yolo_expires = • **YOLO：** 开启（{ $seconds } 秒后过期）
help_header =  **可用命令**
skill_not_configured = ℹ 技能命令 /{ $cmd } 未配置。
skill_load_failed =  无法加载 /{ $cmd } 的技能。
pairing_pending = 您的访问请求正在等待管理员审批。
pairing_submitted = 您的访问请求已提交，管理员将尽快审核。
daily_quota_exceeded = 今日对话额度已达上限（{ $quota } 次/天）。额度将于每日 00:00 UTC（北京时间 08:00）自动刷新。可随时发送 /quota 查看状态与倒计时，或联系管理员提升额度。
mute_confirm = 已闭嘴，接下来我只会在被 @ 时回应。
search_not_configured = 当前智能体需要网络搜索能力，但搜索服务尚未配置。请先在设置中添加并启用搜索服务。
analyzing_image = 正在分析图片…
search_unreachable = 搜索服务已配置但当前无法连接。请检查搜索服务是否正常运行后重试。
daily_budget_blocked = 已达每日预算上限，执行被拦截。请在 Web 设置中调整预算限额后继续使用。
channel_budget_blocked = 此频道的每日预算已用完。其他频道和 Web 会话不受影响。频道所有者可在设置 > 预算中调整限额。
config_next_steps =
    { "\u000A\u000A" }后续步骤：
    { $steps }
component_options_prefix = 选项
component_quick_reply_instruction = ↩ 回复数字选择
placeholder_thinking =  思考中...
placeholder_no_response =  未生成回复。
placeholder_tool_stuck_paused =  这一步连续失败，我先停在这里了。告诉我接下来怎么处理吧。
draft_review_pending = ✏️ 回复已生成草稿，等待审核后发送。
draft_review_reason = AI 生成的回复需要审核后才能发送至频道。
knowledge_patch_review_reason = 会话盲点知识转正建议: { $title }
approval_card_title = ⚠️ **需要审批：{ $action }**
approval_card_severity = 级别：`{ $severity }`
approval_card_open_app = 请打开 Myrm AI 应用查看并处理。
approval_permission_title = 🔐 **外部 Agent 请求你的许可**
approval_draft_title = ✏️ **有一条回复等待你审核**
approval_draft_incoming = **收到的消息**
approval_draft_reply = **待发送的回复**
approval_draft_attachments = **附件：**{ $names }
approval_draft_expiry_discard = 若 { $minutes } 分钟内无人处理，该回复将被丢弃。
approval_draft_expiry_send = 若 { $minutes } 分钟内无人处理，该回复将自动发送。
approval_draft_commands = 想在这里直接处理：发送 `/draft approve { $code }` 批准并发送，或 `/draft reject { $code }` 丢弃。
approval_resolved_approved = ✅ 已由 { $user } 批准
approval_resolved_denied = 🚫 已由 { $user } 拒绝
approval_requires_admin = 只有管理员可以处理这条回复，请打开 Myrm AI 应用查看。
approval_already_resolved = 这个请求已经处理过了。
draft_not_sent_title = 回复未发送
draft_not_sent_body = 已批准的回复没能发送出去，请直接联系对方跟进。
draft_cmd_usage = 用法：`/draft approve <编号>` 或 `/draft reject <编号>`。编号见审核请求（至少 6 位）。
draft_cmd_approved = ✅ 回复 `{ $code }` 已批准，正在发送。
draft_cmd_rejected = ❌ 回复 `{ $code }` 已拒绝，未发送。
draft_cmd_not_found = ℹ 没有与 `{ $code }` 匹配的待审核回复，可能已经处理过了。
draft_cmd_ambiguous = ℹ 有多条待审核回复与 `{ $code }` 匹配，请多输入几位编号。
draft_cmd_error = ❌ 没能处理，请稍后重试。
placeholder_execution_error =  错误：{ $error }
placeholder_request_timeout =  请求超时。
turn_interrupted_by_restart = ⚠️ 服务已停止，这次请求没能完成。服务恢复后请重新发送。
placeholder_retrying =
    
    
    { "[" }重试中... { $attempt }/{ $max_retries }]
durable_outbound_recovered = 已恢复投递，您可能会收到重复消息。
error_rate_limit = API 速率限制 — 模型暂时无法生成回复，请稍后再试。
error_overloaded = AI 服务暂时过载，请稍后再试。
error_billing = 因配置问题服务暂时不可用，请联系管理员。
error_auth = 因配置问题服务暂时不可用，请联系管理员。
error_timeout = 请求超时，请重试。
error_context_overflow = 对话过长，请开始新会话。
error_format = AI 生成了无效格式，请重试。
error_model_not_found = 请求的模型不可用，请选择其他模型。
error_safety_block = 请求被安全过滤器拦截。
error_challenge_blocked = 请求被上游质询或安全验证拦截。
error_tls_certificate = 与 AI 服务的安全连接被拒绝，请联系管理员。
error_response_format = AI 生成了无效格式，请重试。
error_unknown = 处理请求时出现问题，请稍后再试。
error_billing_owner = AI 服务商账户的余额或额度已用尽，请先向服务商充值，再重新发送消息。
error_billing_owner_platform = 您的套餐额度已用完，请在网页端充值或升级套餐，再重新发送消息。
error_auth_owner = AI 服务商拒绝了当前凭据。请在设置 > 模型服务中检查 API Key，或在设置 > 凭据中重新授权账号。
error_model_not_found_owner = 已配置的模型在服务商处不可用，请在设置 > 模型服务中选择其他模型。
cmd_stop = 停止当前正在运行的 Agent 任务
cmd_new = 开始新的对话会话
cmd_compact = 压缩对话上下文以减少 token 消耗
cmd_retry = 重试上一条消息
cmd_undo = 删除最后一轮用户/助手对话
cmd_yolo = 切换 YOLO 模式（跳过工具审批）
cmd_personality = 切换会话个性风格
cmd_bind = 将智能体绑定到此话题或频道
cmd_unbind = 解除智能体与此话题/频道的绑定
cmd_topic = 显示当前话题/频道绑定状态
cmd_draft = 批准或拒绝待审核的回复
cmd_goal = 设定、管理或查看跨轮次持久目标
cmd_subgoal = 动态添加/移除/列出运行中目标的子目标
cmd_steer = 在 Agent 运行中注入新指令进行纠偏
cmd_queue = 将任务排队，在当前任务完成后执行
cmd_background = 在独立后台会话中运行任务，不阻塞当前对话
cmd_status = 显示当前会话状态（token、费用、模型、Agent 状态）
cmd_quota = 查看当前每日对话额度与使用状态
cmd_help = 显示可用命令
cmd_memo = 把语音备忘或会议记录拆解为纪要、待办与记忆
cmd_review-week = 把本周语音备忘、会议笔记与看板阻塞项综合成管理层周报
cat_Session = 会话
cat_Configuration = 配置
cat_Topic = 话题
cat_Goals = 目标
cat_Execution = 执行
cat_Info = 信息
cat_Tasks = 任务
cmd_handoff = 将当前对话转移到其他平台/渠道
cmd_kanban = 管理看板任务，无需打断 Agent
handoff_success =
     对话已转移至 **{ $target }**。
    你现在可以在 { $target } 上继续此对话。
handoff_no_target = 请指定目标渠道。用法：`/handoff <目标渠道>`
handoff_channel_not_found = 渠道 `{ $target }` 未找到或未连接。
handoff_no_pairing = 在 `{ $target }` 上没有找到用户配对。请先在该渠道发送一条消息以建立连接。
handoff_same_channel = 当前已在此渠道 — 无需转移。
handoff_failed = 交接失败：{ $error }
help_alias = （别名：{ $aliases }）
kanban_not_available = 看板任务管理不可用。
kanban_usage =
    📋 **看板命令：**
    `/kanban list` — 列出任务
    `/kanban show <id>` — 任务详情
    `/kanban create <标题>` — 创建任务
    `/kanban comment <id> <消息>` — 添加评论
    `/kanban edit <id> title|desc <文本>` — 编辑任务
    `/kanban complete <id>` — 标记完成
    `/kanban block <id> [原因]` — 阻塞
    `/kanban unblock <id>` — 解除阻塞
    `/kanban archive <id>` — 归档
    `/kanban stats` — 看板统计
kanban_error = ❌ 看板命令执行失败，请检查语法后重试。
session_reset_notify_idle = ℹ️ 会话已自动重置：超过 { $minutes } 分钟无活动。当前为全新对话。
session_reset_notify_daily = ℹ️ 会话已自动重置：每日 { $hour }:00 UTC 定时重置。当前为全新对话。
memory_unavailable = ℹ 记忆系统不可用。
memory_no_pending = ℹ 没有待审批的记忆。
memory_pending_header = 📋 **待审批记忆** ({ $count })：
memory_pending_hint = 使用 `/memory approve <id>` 或 `/memory reject <id>` 审批，或 `/memory approve all` 一键全部批准。
memory_pending_correct = 将替换：{ $target }
memory_pending_trash = 将移入回收站：{ $target }
memory_approved = ✅ 记忆 `{ $id }` 已批准。
memory_rejected = ❌ 记忆 `{ $id }` 已拒绝。
memory_approved_all = ✅ 已批准 { $count } 条待审批记忆。
memory_target_changed = ℹ 记忆 `{ $id }` 已过期：它所针对的记忆在提出后发生了变化。它仍保留在待审批列表中；可用 `/memory reject { $id }` 拒绝，或暂不处理。
memory_approved_partial = ⚠ 已批准 { $count } 条待审批记忆；另有 { $skipped } 条未能批准（它们所针对的记忆已变化，或发生错误）。它们仍保留在待审批列表中，请查看 `/memory pending`。
memory_not_found = ℹ 未找到匹配 `{ $id }` 的待审批记忆。
memory_error = ❌ 记忆命令执行失败，请重试。
cmd_memory = 查看并审批待确认的记忆写入
cmd_learn = 从 URL、文件或对话中教 Agent 学习新技能
cat_Memory = 记忆
cat_Skills = 技能
cat_Productivity = 效率
learn_not_configured = ℹ 当前环境未配置技能学习功能。
learn_failed = ❌ 构建学习提示失败，请重试。
reassurance_still_running = ⏳ 工作中 — { $elapsed } 分钟（{ $steps } 步{ $stage }）
delegation_still_running = ⏳ 后台任务 `[{ $task_id }]` 仍在运行 — { $elapsed } 分钟（{ $steps } 步）
busy_ack_queued = ✅ 收到！Agent 正忙，您的消息已排队（第 { $position }/{ $max_pending } 条）。发起当前任务的人可以用 `/steer <新指令>` 改变它的方向。
busy_ack_queue_full = ⚠️ 队列已满，消息未保存，请稍后重发。
agent_picker_no_agents = 未配置任何智能体。
agent_picker_select = 选择一个智能体：
agent_picker_switched = 已切换至：{ $name }
artifact_deep_link = 查看交互网页
artifact_deep_link_named = { $filename }
deliverable_attached_only = 交付物已附上。
deliverable_oversized_note = { $filename }（{ $size }）超出渠道附件大小限制，未作为附件发送。
deliverable_compressed_note = { $filename }（{ $size }）超出渠道大小限制，已发送压缩版本。
attachment_stripped_note = 附件发送失败，仅发送了文字内容。
attachment_omitted_note = 未发送附件：{ $name }（当前聊天不支持附件）
attachment_withheld_note = 出于安全考虑未发送附件：{ $name }（疑似密钥或凭据文件）
attachment_failed_note = 以下附件未能送达：{ $names }
goal_completed =
    ✅ 目标已完成："{ $objective }"
    { $turns } 轮 · { $duration } 分钟 · { $files } 个文件变更
goal_failed =
    ❌ 目标已结束："{ $objective }"
    { $turns } 轮 · { $duration } 分钟 · { $files } 个文件变更
bang_command_unsupported = ℹ️ 出于安全隔离与沙箱保护，Myrm 不支持在 IM 渠道直接执行 `!shell` 远程命令。如需执行脚本或管理工作区，请在 WebUI 或桌面端控制台中操作，或直接使用自然语言向我提问。
quota_header = [ 配额与使用状态 ]
quota_user = • 用户: { $user }
quota_role = • 角色: { $role }
quota_usage = • 今日用量: { $used } / { $limit }{ $progress }
quota_remaining = • 剩余额度: { $remaining }
quota_reset_time = • 刷新时间: 每日 00:00 UTC（北京时间 08:00）· 约 { $hours } 小时 { $minutes } 分后刷新
quota_reset_time_static = • 刷新时间: 每日 00:00 UTC（北京时间 08:00）自动刷新
quota_unlimited = 无限制
voice_not_admitted = 你没有权限使用此命令，请联系机器人所有者授权。
voice_owner_only = 只有机器人所有者才能让机器人加入或离开语音频道。
voice_disabled = 语音功能未启用。
voice_server_only = 此命令只能在服务器中使用。
voice_channel_required = 请指定一个语音频道，或先加入一个语音频道。
voice_joined = 已加入 **{ $name }**
voice_join_failed = 加入语音频道失败。
voice_left = 已离开语音频道。
voice_not_in_voice = 机器人当前不在语音频道中。
voice_status_connected = 语音状态：**已连接**
voice_status_disconnected = 语音状态：**未连接**
