"""遗留数据修复用的冻结 SQL 语句常量。

[INPUT]
(none — frozen SQL constants)

[OUTPUT]
CLEAR_LEGACY_PROJECT_WORKSPACE_PATHS_SQL（项目里指向不存在沙箱目录的历史假工作区路径清空） / BACKFILL_LEGACY_WAKEUP_NOTICE_SQL（没有标记的后台完成通知行补 followup 标记） / REJECT_LEGACY_TOOL_STUCK_APPROVALS_SQL（遗留的循环守卫暂停 PENDING 审批行置为 REJECTED） / CLEAR_BUILTIN_SEARCH_MEMORY_POLICY_SQL（快速 / 深度搜索预置体行里的记忆策略覆盖清空） / NORMALIZE_RETIRED_PROMPT_MODES_SQL（已退役的 lean / naked 提示词模式行改为 full） / REARM_STALLED_CRON_JOBS_SQL（启用却无下一时刻的周期任务重订） / PAUSE_STALLED_ONCE_CRON_JOBS_SQL（同样停摆的一次性任务置为暂停） / STRIP_RETIRED_RESPONSE_LOCALE_POLICY_SQL（智能体参数里已退役的回复语体键移除） / STRIP_RETIRED_RESPONSE_LOCALE_POLICY_FROM_SNAPSHOTS_SQL（回滚快照里的同一键移除） / STRIP_RETIRED_ANSWER_TOOL_FROM_AGENTS_SQL（智能体能力清单里已退役的 answer_tool 移除） / STRIP_RETIRED_ANSWER_TOOL_FROM_SNAPSHOTS_SQL（回滚快照能力清单里的同一 ID 移除） / STRIP_RETIRED_ANSWER_TOOL_FROM_CRON_JOBS_SQL（定时任务限定清单里与其它 ID 并存的同一 ID 移除，单独存在的不动） / STRIP_RETIRED_MCP_SURFACE_MODE_SQL（智能体参数里已退役的 MCP 暴露面开关键移除） / STRIP_RETIRED_MCP_SURFACE_MODE_FROM_SNAPSHOTS_SQL（回滚快照里的同一键移除） / REBIND_RETIRED_DEEP_SEARCH_CHATS_SQL（仍绑定已退役深度搜索预置体的会话改绑 builtin-general） / DELETE_RETIRED_DEEP_SEARCH_PRESET_SQL（已退役的深度搜索预置体行删除，级联表随行删除、项目默认智能体置空） / CLEAR_FAST_SEARCH_TURN_BUDGET_SQL（快速搜索预置体行里早先种入的轮数与调用数上限清空） / MIGRATE_TASK_APPROVAL_OWNER_SQL（仅把 chat_id 实际指向看板任务且不是聊天 id 的遗留 external_agent_permission 审批迁到 task_id 并清空 chat_id）

[POS]
database 层迁移语句常量：每条常量在 MIGRATION_STATEMENTS 或 INDEX_STATEMENTS 里占一个位置，是一次性的数据修复。语句文本是迁移账本的校验源，
已执行的库依赖它的字节稳定，因此冻结在此，与会继续追加的清单分开。
"""

# Legacy auto-generated project workspace paths pointed at non-existent sandbox dirs.
# Users must re-bind via Mount Wizard after this one-time cleanup.
CLEAR_LEGACY_PROJECT_WORKSPACE_PATHS_SQL = (
    "UPDATE projects SET workspace_path = NULL WHERE workspace_path LIKE '/persistent/workspace/project_%'"
)

# A user row whose id starts with ``wakeup_`` is a wake notice; one without the ``wakeup_notice`` marker is a followup
# notice (the wake it started always ran), so it gets that marker and every reader that skips notices recognises it.
# Selecting the prefix as an id range (up to the character after ``_``) scans the primary key instead of the table,
# and a row that already has a marker is left alone.
BACKFILL_LEGACY_WAKEUP_NOTICE_SQL = (
    "UPDATE messages "
    "SET extra_data = json_set(CASE WHEN json_type(extra_data) = 'object' THEN extra_data ELSE '{}' END, "
    "'$.wakeup_notice', 'followup') "
    "WHERE role = 'user' AND id >= 'wakeup_' AND id < 'wakeup`' "
    "AND json_extract(extra_data, '$.wakeup_notice') IS NULL"
)

# A loop-guard pause (``action_type`` ``tool_stuck``) is not an approval and gets no approval row, so a PENDING row of
# that type is a leftover: it has no ``expires_at``, no expiry sweep reaches it, and it keeps its chat refusing new
# messages. Rejecting it frees the chat; only PENDING rows of that exact action type change.
REJECT_LEGACY_TOOL_STUCK_APPROVALS_SQL = (
    "UPDATE approvals SET status = 'REJECTED', resolved_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
    "WHERE action_type = 'tool_stuck' AND status = 'PENDING'"
)

# The built-in search agents run on the default memory policy and carry no override of their own; a row that
# still holds one is cleared. Only these two ids change: every other agent keeps the policy it has.
CLEAR_BUILTIN_SEARCH_MEMORY_POLICY_SQL = (
    "UPDATE agents SET memory_policy = NULL WHERE id IN ('builtin-fast-search', 'builtin-deep-search')"
)

# The prompt mode is set by the system (``search`` for the built-in search agents, ``full`` for every other agent); the
# two modes that a user could once pick, ``lean`` and ``naked``, no longer exist and become ``full``.
NORMALIZE_RETIRED_PROMPT_MODES_SQL = "UPDATE agents SET prompt_mode = 'full' WHERE prompt_mode IN ('lean', 'naked')"

# An enabled recurring job without a next run time is never run: nothing books a job that has no next slot. It is
# booked as due in 1970, so the startup recovery finds it past its grace, books its real next slot, records a skip and
# starts no run nobody asked for. ``updated_at`` marks the upgrade, so no slot before it is replayed. A job that has a
# next run time is left alone, and a second pass finds nothing to change.
REARM_STALLED_CRON_JOBS_SQL = (
    "UPDATE cron_jobs "
    "SET next_run_at = '1970-01-01 00:00:00.000000', updated_at = strftime('%Y-%m-%d %H:%M:%S', 'now') "
    "WHERE status = 'active' AND next_run_at IS NULL AND json_extract(schedule, '$.kind') != 'once'"
)

# An enabled one-time job without a next run time has no moment to run at; pausing it shows its owner that it needs a
# new time instead of leaving it enabled and silent.
PAUSE_STALLED_ONCE_CRON_JOBS_SQL = (
    "UPDATE cron_jobs SET status = 'paused' "
    "WHERE status = 'active' AND next_run_at IS NULL AND json_extract(schedule, '$.kind') = 'once'"
)

# No code reads the reply-register policy key (``response_locale_policy``), so it is removed
# from every agent that holds one; an agent left with no parameters stores NULL, as every save writes it. A row whose
# ``engine_params`` is NULL, is not valid JSON or has no such key is left alone, and a second pass finds nothing to change.
STRIP_RETIRED_RESPONSE_LOCALE_POLICY_SQL = (
    "UPDATE agents SET engine_params = CASE "
    "WHEN json_remove(engine_params, '$.response_locale_policy') = '{}' THEN NULL "
    "ELSE json_remove(engine_params, '$.response_locale_policy') END "
    "WHERE CASE WHEN json_valid(engine_params) "
    "THEN json_type(engine_params, '$.response_locale_policy') IS NOT NULL ELSE 0 END"
)

# A rollback snapshot holds the agent's parameters too; without this a rollback would write the retired key back into a
# live agent. The edit history is a read-only record and keeps what each version held.
STRIP_RETIRED_RESPONSE_LOCALE_POLICY_FROM_SNAPSHOTS_SQL = (
    "UPDATE agent_profile_snapshots "
    "SET snapshot_data = json_remove(snapshot_data, '$.engine_params.response_locale_policy') "
    "WHERE CASE WHEN json_valid(snapshot_data) "
    "THEN json_type(snapshot_data, '$.engine_params.response_locale_policy') IS NOT NULL ELSE 0 END"
)

# ``answer_tool`` is a retired capability ID and validation rejects it, so an agent whose saved list still holds it could
# no longer be saved. It is dropped from every list that holds it and the other IDs keep their order; a list that held
# nothing else becomes ``[]``, the list a save writes for an agent with no optional capability. A row whose list is NULL,
# is not a JSON array or does not hold the ID is left alone, and a second pass finds nothing to change.
STRIP_RETIRED_ANSWER_TOOL_FROM_AGENTS_SQL = (
    "UPDATE agents SET enabled_builtin_tools = ("
    "SELECT json_group_array(value) FROM (SELECT value FROM json_each(agents.enabled_builtin_tools) "
    "WHERE value IS NOT 'answer_tool' ORDER BY key)) "
    "WHERE CASE WHEN json_valid(enabled_builtin_tools) AND json_type(enabled_builtin_tools) = 'array' "
    "THEN EXISTS (SELECT 1 FROM json_each(agents.enabled_builtin_tools) WHERE value = 'answer_tool') ELSE 0 END"
)

# A rollback snapshot holds the agent's capability list too, and a rollback writes it back into the live agent; the same
# drop keeps the retired ID out of it. The edit history is a read-only record and keeps what each version held.
STRIP_RETIRED_ANSWER_TOOL_FROM_SNAPSHOTS_SQL = (
    "UPDATE agent_profile_snapshots SET snapshot_data = json_set(snapshot_data, '$.enabled_builtin_tools', json(("
    "SELECT json_group_array(value) FROM (SELECT value FROM json_each(agent_profile_snapshots.snapshot_data, "
    "'$.enabled_builtin_tools') WHERE value IS NOT 'answer_tool' ORDER BY key)))) "
    "WHERE CASE WHEN json_valid(snapshot_data) AND json_type(snapshot_data, '$.enabled_builtin_tools') = 'array' "
    "THEN EXISTS (SELECT 1 FROM json_each(agent_profile_snapshots.snapshot_data, '$.enabled_builtin_tools') "
    "WHERE value = 'answer_tool') ELSE 0 END"
)

# A job's ``tools_allowed`` list restricts the tools it may use, and a stored empty list is read back as "no
# restriction". A list that holds the ID next to other IDs loses it; a list that holds nothing else keeps it, so the job
# keeps allowing no tool at all instead of being widened to every tool of its agent. Rows that are NULL, not a JSON
# array or without the ID are left alone, and a second pass finds nothing to change.
STRIP_RETIRED_ANSWER_TOOL_FROM_CRON_JOBS_SQL = (
    "UPDATE cron_jobs SET tools_allowed = ("
    "SELECT json_group_array(value) FROM (SELECT value FROM json_each(cron_jobs.tools_allowed) "
    "WHERE value IS NOT 'answer_tool' ORDER BY key)) "
    "WHERE CASE WHEN json_valid(tools_allowed) AND json_type(tools_allowed) = 'array' "
    "THEN EXISTS (SELECT 1 FROM json_each(cron_jobs.tools_allowed) WHERE value = 'answer_tool') "
    "AND EXISTS (SELECT 1 FROM json_each(cron_jobs.tools_allowed) WHERE value IS NOT 'answer_tool') ELSE 0 END"
)

# ``mcp_surface_mode`` is a key no code reads: every agent is routed by the same thresholds, whatever the key holds
# (``auto``, ``direct_fc`` or ``catalog_invoke``). It is removed from every agent that holds one; an agent left with no
# parameters stores NULL, as every save writes it. A row whose ``engine_params`` is NULL, is not valid JSON or has no
# such key is left alone, and a second pass finds nothing to change.
STRIP_RETIRED_MCP_SURFACE_MODE_SQL = (
    "UPDATE agents SET engine_params = CASE "
    "WHEN json_remove(engine_params, '$.mcp_surface_mode') = '{}' THEN NULL "
    "ELSE json_remove(engine_params, '$.mcp_surface_mode') END "
    "WHERE CASE WHEN json_valid(engine_params) "
    "THEN json_type(engine_params, '$.mcp_surface_mode') IS NOT NULL ELSE 0 END"
)

# A rollback snapshot holds the agent's parameters too; without this a rollback would write ``mcp_surface_mode`` back
# into a live agent. The edit history is a read-only record and keeps what each version held.
STRIP_RETIRED_MCP_SURFACE_MODE_FROM_SNAPSHOTS_SQL = (
    "UPDATE agent_profile_snapshots "
    "SET snapshot_data = json_remove(snapshot_data, '$.engine_params.mcp_surface_mode') "
    "WHERE CASE WHEN json_valid(snapshot_data) "
    "THEN json_type(snapshot_data, '$.engine_params.mcp_surface_mode') IS NOT NULL ELSE 0 END"
)

# The Deep Search preset (``builtin-deep-search``) is retired. A chat that still names it is handed to the general agent
# first, so it keeps working after the row below goes. Only chats that name that exact id change, and a second pass finds
# nothing to change. A database that grew ``chats.agent_id`` through the released ``ALTER TABLE`` carries a foreign key on
# it, and pointing a chat at an agent row that does not exist fails the whole index list (the start then aborts), so
# nothing is rebound unless the general agent's row is there; the delete below then clears the chats' agent through that
# foreign key.
REBIND_RETIRED_DEEP_SEARCH_CHATS_SQL = (
    "UPDATE chats SET agent_id = 'builtin-general' WHERE agent_id = 'builtin-deep-search' "
    "AND EXISTS (SELECT 1 FROM agents WHERE id = 'builtin-general')"
)

# The retired preset's row goes right after that rebind. The tables that reference it lose their rows with it
# (``agent_profile_history``, ``agent_profile_snapshots`` and ``agent_secrets``: ON DELETE CASCADE) and a project that
# defaulted to it ends up with no default (``projects.default_agent_id``: ON DELETE SET NULL); the foreign keys act
# because every connection of the application's engine turns them on. The preset seeding at every start only writes
# the presets that still have a spec, so the row does not come back.
DELETE_RETIRED_DEEP_SEARCH_PRESET_SQL = "DELETE FROM agents WHERE id = 'builtin-deep-search'"

# The Quick Search preset (``builtin-fast-search``) carries no turn budget of its own: a run of it keeps the product-wide
# round budget and loop guards. An earlier release seeded 30 rounds and a tool-call cap of 8 into this row, and the preset
# seeding only writes the values a spec holds, so it never clears them; left in place, a chat that picks the preset in agent
# mode would still stop at them. Built-in agents cannot be edited, so anything on this row is a seeded budget. Only this
# row changes, and a second pass finds nothing to change.
CLEAR_FAST_SEARCH_TURN_BUDGET_SQL = (
    "UPDATE agents SET engine_params = NULL, max_iterations = NULL "
    "WHERE id = 'builtin-fast-search' AND (engine_params IS NOT NULL OR max_iterations IS NOT NULL)"
)

# Task-owned external-agent permission requests used to write the kanban task id into ``chat_id``. Only rows whose
# ``chat_id`` names an existing task (``kt.id``, the table's primary key is ``id``, not ``task_id``) and names no existing
# chat (``c.id``) move: real chat approvals, ids present in both tables, orphans, NULL chat_ids, already-bound rows and
# other action types stay untouched. The correlated target is qualified as ``approvals`` so SQLite cannot resolve it to
# an inner column and silently update zero rows. Re-running changes nothing.
MIGRATE_TASK_APPROVAL_OWNER_SQL = (
    "UPDATE approvals SET task_id = chat_id, chat_id = NULL "
    "WHERE action_type = 'external_agent_permission' AND task_id IS NULL "
    "AND EXISTS (SELECT 1 FROM kanban_tasks kt WHERE kt.id = approvals.chat_id) "
    "AND NOT EXISTS (SELECT 1 FROM chats c WHERE c.id = approvals.chat_id)"
)
