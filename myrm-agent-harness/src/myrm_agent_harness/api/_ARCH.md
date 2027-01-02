# api/

## Overview
Stable public import surface for external consumers (`myrm-agent-server`, third-party agent frameworks). All symbols are lazy-loaded re-exports; core IP may ship as compiled native extensions in release wheels.

## Not to be confused with

| Path | Role |
|------|------|
| `myrm_agent_harness.api.hooks` | **This package** — integration facade for server/desktop (import here) |
| `myrm_agent_harness.agent.hooks` | User profile lifecycle hook system — see [../agent/hooks/_ARCH.md](../agent/hooks/_ARCH.md) |
| `myrm_agent_harness.core.hooks` | Hook type definitions shared across agent and toolkits |

## File Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Core | Lazy export registry for public API; includes the message-provenance primitives (`runtime_human_message`, `last_user_authored_index`) a host middleware needs to write a runtime notice that the harness never mistakes for a new user turn, and `is_driver_closed_error` (tells a Playwright call that failed because the driver process exited, for a host that runs its own Playwright driver and must replace it), and `as_utc` (the one UTC normalization a boundary read goes through: a naive value is read as UTC, an aware one is converted, a calendar extreme raises `ValueError`), and `keep_message_loop_alive` (a host that runs its own Playwright driver calls it before the driver starts, so that a page closing with a call the driver has not answered does not end the client's message loop), and `register_integration_write_social_check` (the host wires its shell integration-write check into the irreversible-social-action predicate at startup), and the cross-process file lock (`exclusive_lock`, `lock_exclusive`, `unlock`) a host takes on a file that several processes write | ✅ |
| __init__.pyi | Core | Static type mirror of the lazy registry: type checkers resolve every export to its real type; kept one-to-one with `_EXPORTS` by `test_api_stub_mirrors_lazy_registry`; one `from … import (…)` statement per module, which `pyproject.toml` exempts from isort's `I001` (isort would split it into one statement per name) | ✅ |
| factory.py | Core | `create_skill_agent`, `SkillAgent` | ✅ |
| types.py | Core | Runtime and streaming DTOs | ✅ |
| config.py | Core | LLM/Agent configuration types (`DEFAULT_MAX_CONTEXT_TOKENS`, `AgentConfig`, `ConfigIncompleteError`, `LLMConfig`, `ToolGatewayConfig`, `ModelIdentity`, `ModelPricing`, `ResolvedContextWindow`, `ResolvedModelMetadata`, `WindowSource`) | ✅ |
| protocols.py | Core | Extension-point Protocol definitions | ✅ |
| hooks.py | Core | Session / skill-agent / memory / bash integration hooks（含目标「提供方额度窗口」等待词汇：`GOAL_WAIT_KIND_KEY` / `GOAL_WAIT_KIND_USAGE_LIMIT` / `GOAL_WAIT_RESUME_AT_KEY` / `PROVIDER_WINDOW_HOLD_MAX_S` / `pause_goal_after_missed_wake` / `ProviderWindowHint` / `deferral_wait_s`（LLM 错误携带的可等待额度窗口，供 cron / kanban 宿主改期而非计失败），供宿主唤醒守护进程读取；含 task intent 与 memory telemetry 只读契约：budget/injection + injection contract；含 privacy 上下文原语：`build_pseudonym_store` / `set_privacy_policy` / `set_pseudonym_store` / `install_memory_pseudonymizer` / `restore_memory_pseudonymizer` 供后台任务桥接隐私策略、假名化 store 与 regex 假名化闭包；含 LLM 密钥续期登记：`set_api_key_refresher` 由宿主登记一个续期函数，TransportChatModel 每次异步请求前用它续期会过期的密钥，如订阅 OAuth 访问令牌；含应用归因登记：`ClientAttribution` / `set_client_attribution` 由宿主登记应用身份（站点 URL、应用名、OpenRouter 类别、Vercel User-Agent），发往 OpenRouter 与 Vercel AI Gateway 的模型请求据此带上归因头，未登记则一个归因头都不发；`vercel_headers` 让宿主自建的 Vercel 请求取同一组头；含共享 Python 环境重置：`discard_shared_venv` 供宿主在无进程占用时（如启动阶段）清除共享 venv，下次执行命令时从空解释器重建） | ✅ |
| skills.py | Core | Skill frontmatter parse, metadata builders, content hash, surrogate-safe `load_clean_yaml`, the SKILL.md text on disk (`read_skill_md`) and the agent hosts' project skill directories (`WORKSPACE_SKILL_DIRS`) | ✅ |
| subagents.py | Core | `build_parent_delegatable_toolkit` — public subagent delegation helper for server wiring；`get_subagent_checkpointer` / `delete_subagent_checkpoint` — shared subagent checkpointer（HITL 审批存活与线程恢复、终态内存清理） | ✅ |
| security.py | Core | 安全门面：ManagedApprovalPolicy、SpendGovernor、原子工作区快照与一键回滚（WorkspaceSnapshotResult / create_workspace_snapshot / rollback_workspace_snapshot）、桌面锁屏探针与在场读数（ScreenDetector / get_default_screen_detector / ScreenLockState / hid_idle_seconds）、宿主遮罩窗截图排除注入（exclude_capture_windows）、出站隐私闸（set_process_privacy_policy 发布进程级隐私策略，覆盖标题/摘要/记忆提取等无 agent 运行的 TransportChatModel 调用；sanitize_outbound_text 按当前策略脱敏单段文本；preview_privacy_policy 在不留痕的前提下预演一段文本经策略处理后模型会看到什么，供设置页试验规则）、不可信入口围栏开关（set_untrusted_ingress 整轮置位，untrusted_ingress_scope 按作用域置位并在退出时还原，is_untrusted_ingress_active 读取当前状态）、隐私梯度与缺失语义门禁的阻断异常（PrivacyFailClosedViolationError / MissingSemanticsBlockedError，带类型导出，宿主按类型拦截并向用户展示阻断原因）、宿主自己发起的 git 命令的加固 argv（hardened_git_argv / hardened_git_argv_async 返回一条命令的完整 `git` 命令行，可用 `config=` 追加 `key=value`（如提交身份），仓库自带配置无法借它执行程序；HARDENED_GIT_ENV 是会写树的命令要并入环境的无提示设置（`GIT_TERMINAL_PROMPT=0`）；GitHardeningError 表示仓库配置无法安全中和、不应运行 git）、外发 URL 的规范写法与语法校验（parse_outbound_url 返回规范 URL 与主机名，或拒绝原因）、凭据绑定（CredentialBinding，`of()` 规范化网站来源与桌面应用，未绑定即 None）、撤销某网站的登录（`sign_out_of_contexts` 清除存活上下文里该网站的 Cookie 与 origin 存储，`delete_saved_sessions_of` 删除保存的、含该网站登录的会话；凭据删除或改绑到别的网站时调用）、撤销被阻断的异常（SignOutBlockedError：某个存活浏览器不支持 DevTools 协议、无法清除存储时抛出，调用方保留凭据，关闭该浏览器后重试） | ✅ |
| delegation.py | Core | The delegation surface of a host that embeds the harness: `RuntimePool`, `RuntimeConfig`, `ClientIdentity`, the event and error types a turn streams, `PermissionBroker` with its request and verdict, `CliSessionStore`, `BriefTurn` / `HistoryProvider` / `HISTORY_RELAYED_STATUS` (the earlier messages a host hands a session that starts fresh, and the status update that says it did), the MCP server configs, `preflight` with `PreflightOutcome` / `PreflightResult` (whether an agent can take a turn now, judged by a real handshake that runs no turn), `create_invoke_acp_agent_tool` and `reap_orphaned_agents` (the sweep a host runs once when it starts, to end the agents a killed host left running). Submodule-only on purpose: `RuntimeConfig` and `RuntimeEvent` would sit next to `AgentRuntimeConfig` and `AgentStreamEvent` in the flat registry and read as the same thing. The surface is a promise of compatibility, so `tests/api/test_public_surface.py` spells the list out; subscription login, credential state, CLI installation and the inbound ACP server are not in it. Imports without the `acp` extra (only a turn on an ACP agent needs it) | ✅ |
| git_workspace.py | Core | The git workspace surface of a host that gives each session or task a worktree of its own: `add_worktree` / `attach_branch` / `remove_worktree` / `worktree_is_dirty` / `delete_branch` / `unused_branch_name` / `branch_only_commits` / `head_only_commits` / `prune_worktrees`, `head_branch` / `unfinished_operation`, `commit_all` / `commit_paths` / `commit_if_dirty` / `land_branch` / `recover_interrupted_landing` (`LandingResult`, `LandingStatus`), `repository_status` / `change_diffs` / `commits_ahead`, `initialize_worktree`, `resolve_push_target` / `push_branch` / `create_pull_request` and the result and error types of them. Every command runs through the hardened git argv; only a delivery a person started opens the network, one transport at a time, with that person's own credentials. Submodule-only like `delegation.py`; `tests/api/test_public_surface.py` spells the list out, and `run_git_network` and `run_process` are deliberately not in it. | ✅ |
| terminal.py | Core | The terminal surface of a host that shows a shell or a vendor's login command in a terminal emulator: `open_terminal`, `terminal_supported`, `Terminal`, `TerminalSize`, `TerminalUnavailableError`, `DEFAULT_TERM`, `MAX_TERMINAL_DIMENSION`. The host decides who may open one and where it starts; the toolkit owns the pty and the cleanup of the process tree. | ✅ |
| routing.py | Core | `route_task`, `route_task_specialty`, `RoutingTier`, `TaskSpecialty` — public LLM routing facade | ✅ |

## Tests

- `tests/api/test_public_surface.py` — public `__all__`, lazy exports, `.pyi` stub parity with `_EXPORTS`, submodule smoke, distribution mode

## Key Dependencies

- `agent._factory.builder` (POS: SkillAgent assembly pipeline)
- `agent.skill_agent.factory` (POS: Agent factory facade re-export)
- `agent.types` (POS: Agent core runtime type definitions)
- `core.events.types` (POS: Event type definitions)
- `backends.skills.protocols` (POS: Skill backend protocol definition)

## Distribution

See [DISTRIBUTION_SYSTEM.md](../../../harness_packaging/DISTRIBUTION_SYSTEM.md).
