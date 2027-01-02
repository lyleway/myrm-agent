"""迁移语句清单第 3 段：``MIGRATION_STATEMENTS`` 自第 180 位起，新语句追加在本文件末尾。

[INPUT]
app.database.migrations._sql_constants::MIGRATE_TASK_APPROVAL_OWNER_SQL 等冻结 SQL 常量 (POS: 遗留数据修复语句，本段按位置引用)
app.database.personality_style_merge::MERGE_AGENT_PERSONALITY_STYLE_INTO_SYSTEM_PROMPT_SQL (POS: 沟通风格并入 system_prompt 的冻结语句)

[OUTPUT]
MIGRATION_STATEMENTS_3: 第 180 位起的迁移语句

[POS]
database 层迁移语句，清单的最后一段。版本号是语句在整条清单里的下标，已发布的语句不删、不改、不挪位；
本文件接近 400 行时，新开 _migration_statements_4.py 接着追加，并在 __init__.py 的拼接处按顺序加入。
"""

from app.database.personality_style_merge import MERGE_AGENT_PERSONALITY_STYLE_INTO_SYSTEM_PROMPT_SQL

from ._sql_constants import (
    BACKFILL_LEGACY_WAKEUP_NOTICE_SQL,
    CLEAR_BUILTIN_SEARCH_MEMORY_POLICY_SQL,
    CLEAR_LEGACY_PROJECT_WORKSPACE_PATHS_SQL,
    MIGRATE_TASK_APPROVAL_OWNER_SQL,
    NORMALIZE_RETIRED_PROMPT_MODES_SQL,
    PAUSE_STALLED_ONCE_CRON_JOBS_SQL,
    REARM_STALLED_CRON_JOBS_SQL,
    REJECT_LEGACY_TOOL_STUCK_APPROVALS_SQL,
    STRIP_RETIRED_ANSWER_TOOL_FROM_AGENTS_SQL,
    STRIP_RETIRED_ANSWER_TOOL_FROM_CRON_JOBS_SQL,
    STRIP_RETIRED_ANSWER_TOOL_FROM_SNAPSHOTS_SQL,
    STRIP_RETIRED_RESPONSE_LOCALE_POLICY_FROM_SNAPSHOTS_SQL,
    STRIP_RETIRED_RESPONSE_LOCALE_POLICY_SQL,
)

MIGRATION_STATEMENTS_3: list[str] = [
    CLEAR_LEGACY_PROJECT_WORKSPACE_PATHS_SQL,
    "ALTER TABLE agents ADD COLUMN memory_extraction_preset VARCHAR(32) NOT NULL DEFAULT 'auto'",
    # V182: forward-fix for baselined DBs that predated session_access_roots at V128 insert.
    "ALTER TABLE chats ADD COLUMN session_access_roots JSON",
    # Dynamic Workflow binding on cron jobs (harness cron engine reads these columns).
    # IMPORTANT: MIGRATION_STATEMENTS / INDEX_STATEMENTS are APPEND-ONLY — never
    # insert/reorder statements in the middle of the list. Engine versions come from
    # enumerate(list_index); an insertion silently reuses prior version numbers and the
    # engine only warns (never re-runs) on checksum mismatch, permanently skipping the
    # displaced migration.
    "ALTER TABLE cron_jobs ADD COLUMN workflow_template_id VARCHAR(64)",
    "ALTER TABLE cron_jobs ADD COLUMN workflow_template_args JSON",
    # Per-task model override (KanbanPerTaskModelStrategyOverride)
    "ALTER TABLE kanban_tasks ADD COLUMN model_override VARCHAR(255)",
    # V186: kanban require_approval — moved here from INDEX_STATEMENTS where version
    # drift (V142) permanently skipped it (checksum mismatch; engine warns, never re-runs).
    # This is the single source of truth; INDEX_STATEMENTS no longer carries the DDL.
    "ALTER TABLE kanban_tasks ADD COLUMN require_approval BOOLEAN NOT NULL DEFAULT 0",
    # Per-agent default chat security preset (hitl/accept_edits/explore)
    "ALTER TABLE agents ADD COLUMN default_security_preset VARCHAR(20)",
    # Persist the 9th board setting (block_recurrence_limit): the dispatcher's
    # block→unblock→TRIAGE escalation threshold. New DBs get the column from
    # create_all; this append-only ALTER covers existing databases (the
    # migration engine skips duplicate-column errors idempotently).
    "ALTER TABLE kanban_boards ADD COLUMN block_recurrence_limit INTEGER NOT NULL DEFAULT 2",
    # Per-agent team roster discovery control: team leaders dynamically scan
    # agents with allow_discovery=True; column persisted here for existing DBs.
    "ALTER TABLE agents ADD COLUMN allow_discovery BOOLEAN NOT NULL DEFAULT 1",
    # Permission usage log needs user_id for audit: new DBs get the column from
    # create_all; this append-only ALTER covers existing databases (the
    # migration engine skips duplicate-column errors idempotently). The default
    # matches the harness session_id_var fallback ("default_session").
    "ALTER TABLE skill_permission_usage_logs ADD COLUMN user_id VARCHAR(255) NOT NULL DEFAULT 'default_session'",
    # Password-protected share rows persist their share_path (the token cannot be
    # rebuilt because the password is never stored); unprotected rows keep the
    # column NULL and rebuild the path on demand. New DBs get the column from
    # create_all; this append-only ALTER covers existing databases.
    "ALTER TABLE artifact_share_records ADD COLUMN share_path VARCHAR(512)",
    # Chat share revocation is per-token: the current active token fingerprint is
    # persisted on create and moved into the revoked-fingerprint set on revoke, so
    # recreating a share for the same chat can never resurrect an old revoked link.
    # New DBs get the columns from create_all; these append-only ALTERs cover
    # existing databases (the migration engine skips duplicate-column errors).
    "ALTER TABLE chats ADD COLUMN share_token_fingerprint VARCHAR(64)",
    "ALTER TABLE chats ADD COLUMN share_revoked_fingerprints JSON",
    # Chat share status query: the active share's expiry (unix seconds) and
    # password-protection flag are persisted on create so the GUI can display
    # the current share state and rebuild unprotected links deterministically.
    "ALTER TABLE chats ADD COLUMN share_token_expires_at INTEGER",
    "ALTER TABLE chats ADD COLUMN share_token_protected BOOLEAN",
    # agent_turns/agent_events 表不存在于当前 schema：agent 事件以 harness
    # JSONL event-log 为 SSOT，这两个表在全新库中不创建，此处为存量库清表。
    "DROP TABLE IF EXISTS agent_events",
    "DROP TABLE IF EXISTS agent_turns",
    # Hosted MCP / sub-agent allowlist scope: agent_id column + 5-column unique index.
    # New DBs get these from create_all; append-only ALTER covers existing databases.
    "ALTER TABLE user_tool_allowlist ADD COLUMN agent_id VARCHAR(255) NOT NULL DEFAULT ''",
    "DROP INDEX IF EXISTS uq_user_allowlist_final",
    """CREATE UNIQUE INDEX IF NOT EXISTS uq_user_allowlist_final
        ON user_tool_allowlist(permission, tool_name, tool_args_hash, command_pattern, agent_id)""",
    "ALTER TABLE user_tool_allowlist ADD COLUMN expires_at TIMESTAMP",
    "ALTER TABLE cron_jobs ADD COLUMN skill_ids JSON",
    "ALTER TABLE agents ADD COLUMN responsibility_scope TEXT",
    "ALTER TABLE agents ADD COLUMN owner_label VARCHAR(100)",
    "ALTER TABLE agents ADD COLUMN acceptance_criteria JSON",
    # Session tags (ChatModel.tags): new DBs get the column from create_all; existing DBs need it appended.
    "ALTER TABLE chats ADD COLUMN tags JSON NOT NULL DEFAULT '[]'",
    # message_filter_config.pii_mode has no ORM field: an existing NOT NULL column without a default rejects ORM inserts, so drop it.
    "ALTER TABLE message_filter_config DROP COLUMN pii_mode",
    # Manus Scheduled Tasks 2.0: project binding for cron_jobs
    "ALTER TABLE cron_jobs ADD COLUMN project_id VARCHAR(255) REFERENCES projects(id) ON DELETE SET NULL",
    # The message-filter admin tables have no ORM model or reader: the live filter reads MESSAGE_FILTER_ENABLED / ADMIN_API_KEYS.
    "DROP TABLE IF EXISTS message_filter_config",
    "DROP TABLE IF EXISTS message_filter_rules",
    "DROP TABLE IF EXISTS message_filter_audit",
    "DROP TABLE IF EXISTS message_filter_config_history",
    # Retired batch-optimization tables: no model, route or page reads or writes them.
    "DROP TABLE IF EXISTS batch_audit_logs",
    "DROP TABLE IF EXISTS batch_optimization_tasks",
    # The offline durable-task table has no model, route or startup hook that reads or writes it.
    "DROP TABLE IF EXISTS offline_durable_tasks",
    # No model, route or page reads or writes the shadow A/B tables or the per-version quality score.
    "DROP TABLE IF EXISTS skill_shadow_samples",
    "DROP TABLE IF EXISTS skill_ab_test_results",
    "DROP TABLE IF EXISTS skill_optimization_records",
    "DROP TABLE IF EXISTS skill_quality_history",
    "ALTER TABLE skill_versions DROP COLUMN quality_score",
    # Evolution proposals live in approval_records; no model, route or page reads or writes pending_evolutions.
    "DROP TABLE IF EXISTS pending_evolutions",
    # A risk rule only blocks, so neither table keeps an ``action`` column. A rule stored with another action held nothing:
    # it is disabled before the column goes, because left enabled it would hold messages its author never meant to hold.
    "UPDATE risk_rules SET is_enabled = 0 WHERE action != 'block'",
    "ALTER TABLE risk_rules DROP COLUMN action",
    "ALTER TABLE risk_hits DROP COLUMN action",
    # A hit log holds a position or the timeout marker, never the matched text (a key, a number, an address).
    """UPDATE risk_hits SET match_summary = ''
    WHERE match_summary != '' AND match_summary != '(matching timed out)' AND match_summary NOT LIKE 'chars:%'""",
    # Capability token ``code_interpreter_tool`` -> ``code_interpreter``, the permission type the security engine
    # matches; the old token matched no permission, so a job or profile that declared it never got the capability.
    """UPDATE cron_jobs SET required_capabilities = REPLACE(required_capabilities, '"code_interpreter_tool"', '"code_interpreter"')
    WHERE required_capabilities LIKE '%"code_interpreter_tool"%'""",
    """UPDATE agents SET security_overrides = REPLACE(security_overrides, '"code_interpreter_tool"', '"code_interpreter"')
    WHERE security_overrides LIKE '%"code_interpreter_tool"%'""",
    """UPDATE security_profiles SET config_json = REPLACE(config_json, '"code_interpreter_tool"', '"code_interpreter"')
    WHERE config_json LIKE '%"code_interpreter_tool"%'""",
    # The reason, kind and wake-up time of a block exist only while the task is blocked: clear them from a task that
    # sits in another column, where they would show a reason and a countdown for a block it no longer has.
    """UPDATE kanban_tasks SET blocked_reason = NULL, block_kind = NULL, scheduled_until = NULL
    WHERE status != 'blocked' AND (blocked_reason IS NOT NULL OR block_kind IS NOT NULL OR scheduled_until IS NOT NULL)""",
    # The runtime-meter ledgers (search quota, browser runtime, sandbox workload) have no model, route or page:
    # no production path ever wrote them.
    "DROP TABLE IF EXISTS search_quota_records",
    "DROP TABLE IF EXISTS browser_runtime_records",
    "DROP TABLE IF EXISTS sandbox_workload_records",
    "ALTER TABLE chats ADD COLUMN history_sync_token VARCHAR(64)",
    # Channel pairing role/quota: the ORM gained both fields without a migration, so every
    # SELECT on channel_pairings failed with "no such column: channel_pairings.role" and the
    # cron scheduler health endpoint answered 51002 ("Database operation failed"), which the
    # AppLayout banner rendered as "scheduler stopped".
    "ALTER TABLE channel_pairings ADD COLUMN role VARCHAR(20) NOT NULL DEFAULT 'member'",
    "ALTER TABLE channel_pairings ADD COLUMN daily_quota INTEGER",
    # Columns the ORM declares on tables that predate them. Fresh databases get them from
    # create_all, but an existing database needs the ALTER or every query on the table dies
    # with "no such column" (the failure mode that turned the scheduler banner red).
    "ALTER TABLE agents ADD COLUMN mounted_skill_ids JSON",
    "ALTER TABLE agents ADD COLUMN memory_decay_profile VARCHAR(32) NOT NULL DEFAULT 'normal'",
    "ALTER TABLE agents ADD COLUMN engine_params JSON",
    "ALTER TABLE agents ADD COLUMN tool_gateway_config JSON",
    "ALTER TABLE kanban_boards ADD COLUMN specify_max_tokens INTEGER NOT NULL DEFAULT 6000",
    "ALTER TABLE kanban_boards ADD COLUMN auto_specify_on_create BOOLEAN NOT NULL DEFAULT 0",
    # CLI-native session ids of external agents, so a server restart resumes the same external conversation.
    # New DBs get the column from create_all; this append-only ALTER covers existing databases.
    "ALTER TABLE chats ADD COLUMN external_cli_sessions JSON",
    BACKFILL_LEGACY_WAKEUP_NOTICE_SQL,
    REJECT_LEGACY_TOOL_STUCK_APPROVALS_SQL,
    # Isolation comes from automatic file snapshots, so the git-worktree sandbox root is no longer stored.
    "ALTER TABLE chats DROP COLUMN sandbox_base_dir",
    CLEAR_BUILTIN_SEARCH_MEMORY_POLICY_SQL,
    # A communication style is now ordinary system-prompt text; this keeps the style of every custom agent that chose one.
    MERGE_AGENT_PERSONALITY_STYLE_INTO_SYSTEM_PROMPT_SQL,
    "ALTER TABLE agents DROP COLUMN personality_style",
    "ALTER TABLE agent_profile_history DROP COLUMN personality_style",
    NORMALIZE_RETIRED_PROMPT_MODES_SQL,
    # No model maps an agent's responsibility scope, owner label or acceptance criteria, and nothing reads or writes them.
    "ALTER TABLE agents DROP COLUMN responsibility_scope",
    "ALTER TABLE agents DROP COLUMN owner_label",
    "ALTER TABLE agents DROP COLUMN acceptance_criteria",
    REARM_STALLED_CRON_JOBS_SQL,
    PAUSE_STALLED_ONCE_CRON_JOBS_SQL,
    STRIP_RETIRED_RESPONSE_LOCALE_POLICY_SQL,
    STRIP_RETIRED_RESPONSE_LOCALE_POLICY_FROM_SNAPSHOTS_SQL,
    # Cron runs no longer carry a hash chain, so the two hash columns of cron_runs are gone.
    "ALTER TABLE cron_runs DROP COLUMN integrity_hash",
    "ALTER TABLE cron_runs DROP COLUMN prev_hash",
    # Why the scheduler paused a job by itself; jobs paused before this column existed simply have no reason.
    "ALTER TABLE cron_jobs ADD COLUMN paused_reason VARCHAR(20)",
    # The workspace file an artifact tracks, so a deploy finds the files that ship with it by path instead of by file
    # name. New DBs get the column from create_all; this append-only ALTER covers existing databases, whose rows stay
    # NULL: the path of a file registered earlier is unknown.
    "ALTER TABLE artifacts ADD COLUMN source_path VARCHAR(1024)",
    # The search agent's answer-gate tool is gone, so its ID leaves every stored capability list.
    STRIP_RETIRED_ANSWER_TOOL_FROM_AGENTS_SQL,
    STRIP_RETIRED_ANSWER_TOOL_FROM_SNAPSHOTS_SQL,
    STRIP_RETIRED_ANSWER_TOOL_FROM_CRON_JOBS_SQL,
    # The external agent that runs a kanban task in place of the built-in worker. Tasks made before it ran on the
    # worker, so they stay NULL.
    "ALTER TABLE kanban_tasks ADD COLUMN external_agent VARCHAR(255)",
    # The external CLI sessions of a task (see KanbanTaskModel.external_cli_sessions); a task that never ran on an
    # external agent has none.
    "ALTER TABLE kanban_tasks ADD COLUMN external_cli_sessions JSON",
    # The further repositories a task spans (see KanbanTaskModel.extra_repos_json); every task made before it works in
    # one repository, so its rows stay NULL and no row is rewritten.
    "ALTER TABLE kanban_tasks ADD COLUMN extra_repos JSON",
    # The busy-input mode an agent asks of the chat composer (see Agent.busy_input_mode); NULL keeps the composer default.
    # New DBs get the column from create_all; this append-only ALTER covers existing databases.
    "ALTER TABLE agents ADD COLUMN busy_input_mode VARCHAR(16)",
    # What a task's external agent may do without asking (see KanbanTaskModel.external_permission_mode); every task made
    # before it kept asking, which is what the default gives them.
    "ALTER TABLE kanban_tasks ADD COLUMN external_permission_mode VARCHAR(16) NOT NULL DEFAULT 'safe'",
    # The standing permission rules of a chat (see Chat.external_agent_permission_rules); a chat made before it has none.
    # New DBs get the column from create_all; this append-only ALTER covers existing databases.
    "ALTER TABLE chats ADD COLUMN external_agent_permission_rules JSON",
    # The parked-turn security overlay belongs to its chat, so a hard delete of the chat removes it (see ChatParkedOverlay).
    # SQLite cannot add a foreign key to an existing table: the table is rebuilt, dropping rows whose chat is already gone.
    # Each statement commits with its ledger row, so an interrupted run resumes at the next statement, never re-drops.
    """CREATE TABLE IF NOT EXISTS chat_parked_overlays_v2 (
        chat_id VARCHAR(255) NOT NULL PRIMARY KEY REFERENCES chats(id) ON DELETE CASCADE,
        security_overlay JSON NOT NULL
    )""",
    """INSERT INTO chat_parked_overlays_v2 (chat_id, security_overlay)
        SELECT chat_id, security_overlay FROM chat_parked_overlays WHERE chat_id IN (SELECT id FROM chats)""",
    """DROP TABLE IF EXISTS chat_parked_overlays""",
    """ALTER TABLE chat_parked_overlays_v2 RENAME TO chat_parked_overlays""",
    # Commands answered without a turn keep their ledger row and count toward no quota (ChannelMessageModel.is_command).
    "ALTER TABLE channel_messages ADD COLUMN is_command BOOLEAN NOT NULL DEFAULT 0",
    # The ledger keeps no message text in any outcome (see OutboundActionLedgerModel), so both text columns go, and with
    # them every stored summary and hash, blocked rows included. A ledger created from the models has neither column;
    # the engine skips the drop there as an idempotent no-op.
    "ALTER TABLE outbound_action_ledger DROP COLUMN content_summary",
    "ALTER TABLE outbound_action_ledger DROP COLUMN content_hash",
    # Failed attempts keep the exception class name only (see OutboundDispatchMixin._deliver); the exception text that
    # rows stored before is cleared, since a provider can quote the message back in it.
    "UPDATE outbound_action_ledger SET error_detail = NULL WHERE outcome IN ('failed', 'unconfirmed')",
    # Fill bindings (see VaultCredential.origin). Logins saved before them stay unbound and are never filled until bound.
    # create_all adds these columns on fresh databases, where the engine skips the ALTER as already in place.
    "ALTER TABLE vault_credentials ADD COLUMN origin VARCHAR(255)",
    "ALTER TABLE vault_credentials ADD COLUMN desktop_app_id VARCHAR(255)",
    # Native push device tokens per host and device (see MobilePushDevice); create_all skips this on fresh databases.
    """CREATE TABLE IF NOT EXISTS mobile_push_devices (
        host_id VARCHAR(64) NOT NULL,
        device_id VARCHAR(128) NOT NULL,
        transport VARCHAR(16) NOT NULL,
        token TEXT NOT NULL,
        credential_class VARCHAR(16),
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (host_id, device_id, transport)
    )""",
    # A kanban task's own approval subject (see ApprovalRecord.task_id); task permission approvals keep chat_id NULL so
    # they never block a shared chat. Existing databases gain the nullable column here, then the exact legacy rows move.
    "ALTER TABLE approvals ADD COLUMN task_id VARCHAR(255)",
    MIGRATE_TASK_APPROVAL_OWNER_SQL,
]
