"""External agent delegation setup and direct-delegate streaming.

[INPUT]
- myrm_agent_harness.toolkits.acp (POS: 外部 Agent 委托协议框架)
- app.config.deploy_mode (POS: 部署模式检测)
- app.platform_utils.workspace_root::get_workspace_root (POS: 进程默认工作区，聊天没有声明工作区时的落点) [lazy]
- myrm_agent_harness.agent.security.session_access::get_session_access_roots (POS: 这个聊天此刻持有的文件夹授权，随授权与收回实时变化) [lazy]
- .external_agents_runtime_config (POS: 外部 Agent 配置归一化层)
- app.services.external_agents.cli_session_store::ChatCliSessionStore (POS: chat 行持久化的外部 CLI 会话 id，服务重启后续接同一外部对话) [lazy]
- app.services.external_agents.delegation::delegation_prompt, stage_images, stream_direct_delegate (POS: 外部 Agent 直连委托：用户回合 → CLI 提示词与图片文件、CLI 回合 → 前端 SSE 事件流) [lazy]
- app.services.external_agents.permission_rules::ChatPermissionRules (POS: 一个聊天的常驻权限规则，权限仲裁器在询问之前先查) [lazy]

[OUTPUT]
- build_runtime_pool: a RuntimePool with the resolved agent configs registered, for every entry that runs delegated turns (chat, kanban task)
- agent_runtime_configs: the runtime config each usable agent runs under, by name, for what reads an agent's saved sessions (no pool, no MCP server)
- ExternalAgentsMixin: 外部 Agent 初始化与直接委托流式执行的 Mixin；两个入口（模型发起的工具、用户直连）共用同一个委派工作区（`_delegation_workspace`）与同一份额外文件夹（`_delegation_roots`），回合启动目录只来自前者，额外文件夹只来自聊天此刻持有的可写授权；也共用同一个权限仲裁器（`_permission_broker`），它带着这个聊天的常驻规则（`_permission_rules`，无痕聊天与没有聊天行的运行没有）
- should_mount_invoke_acp_agent_tool(): CLI Visual 内置 Agent 直接驱动外部 CLI，不给模型挂 invoke_acp_agent_tool
- needs_runtime_pool(): factory 是否 eager 初始化 RuntimePool（与 stream lazy path 对齐）
- BUILTIN_CLI_VISUAL_AGENT_ID: CLI Visual 内置 Agent 标识
- chat scope 路径：ChatRuntimePoolRegistry + ChatScopedRuntimePoolFacade 接线；池带 ChatCliSessionStore，CLI 会话 id 随 chat 落库

[POS]
外部 Agent 委托层。负责 RuntimePool 初始化、CLI/ACP 后端注册、
本地模式自动检测（请求热路径使用 path-only 探测，版本探测留给设置态），
以及绕过 LangChain 直接向前端流式转发外部 Agent 事件。
Settings auth/status 仅报告安装/登录态。
有 chat scope 时经 ChatRuntimePoolRegistry 跨消息复用 pool（CLI --resume，会话 id 落在 chat 行，服务重启后仍续接），
ChatScopedRuntimePoolFacade 让 registry 知道哪些委托 turn 在途（同一后端的 turn 由 RuntimePool 串行，不同 agent 并行）。
"""

from __future__ import annotations

import logging
import os
from contextlib import aclosing
from typing import TYPE_CHECKING

from . import external_agents_runtime_config as _runtime_cfg_helpers

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from myrm_agent_harness.api.delegation import HistoryProvider
    from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
    from myrm_agent_harness.toolkits.acp.types import CliSessionStore, DelegationPool, PermissionBroker, RuntimeConfig
    from myrm_agent_harness.utils import CancellationToken

    from app.services.external_agents.permission_rules import ChatPermissionRules

logger = logging.getLogger(__name__)

BUILTIN_CLI_VISUAL_AGENT_ID = "builtin-cli_visual"

_auth_mode = _runtime_cfg_helpers._auth_mode
_cfg_int = _runtime_cfg_helpers._cfg_int
_config_fingerprint = _runtime_cfg_helpers._config_fingerprint
_resolve_external_agent_cfgs = _runtime_cfg_helpers._resolve_external_agent_cfgs
_register_backends_on_pool = _runtime_cfg_helpers._register_backends_on_pool


def should_mount_invoke_acp_agent_tool(*, agent_id: str | None) -> bool:
    """Return False for the agent that drives its external CLI directly, so the model has no tool for it."""
    return agent_id != BUILTIN_CLI_VISUAL_AGENT_ID


def needs_runtime_pool(*, enable_external_cli: bool, agent_id: str | None) -> bool:
    """Return True when factory should eagerly init RuntimePool (not lazy stream path)."""
    return enable_external_cli or agent_id == BUILTIN_CLI_VISUAL_AGENT_ID


def _runtime_pool_scope_id(agent: object) -> str | None:
    scope = getattr(agent, "_runtime_pool_scope_id", None)
    if isinstance(scope, str) and scope.strip():
        return scope.strip()
    chat_id = getattr(agent, "chat_id", None)
    if isinstance(chat_id, str) and chat_id.strip():
        return chat_id.strip()
    return None


async def resolve_external_agent_backends(
    external_agents_config: list[dict[str, object]] | None,
) -> list[dict[str, object]] | None:
    """Return resolved external agent configs (explicit Settings or local auto-detect)."""
    return await _resolve_external_agent_cfgs(external_agents_config)


def build_runtime_pool(
    agent_cfgs: list[dict[str, object]],
    *,
    memory_agent_id: str,
    session_store: CliSessionStore | None = None,
) -> RuntimePool:
    """A pool with every usable entry of ``agent_cfgs`` registered.

    ``session_store`` is where the pool keeps the agents' CLI session ids (the chat or task the pool serves), so a
    conversation outlives the pool; ``memory_agent_id`` is the Myrm agent whose memory an agent that shares memory is given.
    """
    from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool

    pool = RuntimePool(max_concurrent=4, cli_session_store=session_store)
    _register_backends_on_pool(pool, agent_cfgs, memory_agent_id=memory_agent_id)
    return pool


def agent_runtime_configs(agent_cfgs: list[dict[str, object]]) -> dict[str, RuntimeConfig]:
    """The runtime config each usable entry of ``agent_cfgs`` runs under, by agent name.

    It is the config the pool registers, minus the MCP servers a turn is given: reading the sessions an agent has saved
    needs the agent as it is run, not a pool to run a turn in.
    """
    return _runtime_cfg_helpers.runtime_configs(agent_cfgs)


class ExternalAgentsMixin:
    """Mixin providing external agent delegation and direct-delegate streaming."""

    if TYPE_CHECKING:
        external_agents_config: list[dict[str, object]] | None
        _runtime_pool: DelegationPool | None
        _runtime_pool_scope_id: str | None
        _runtime_pool_from_registry: bool
        _owned_runtime_pool: RuntimePool | None
        declared_allowed_roots: tuple[str, ...]
        chat_id: str | None
        agent_id: str | None
        locale: str | None
        quote: str | None

    async def _setup_external_agents(
        self,
        tools: list[object],
        *,
        mount_invoke_acp_agent_tool: bool | None = None,
    ) -> None:
        """Set up external agent delegation via RuntimePool.

        Parses external_agents_config (from UserConfig 'externalAgents'),
        registers each enabled agent as a RuntimeBackend, and optionally adds the
        invoke_acp_agent_tool tool. In local mode, auto-discovers local CLI agents
        when no explicit config is provided.

        Failures are caught and logged — they never block Agent initialization.
        """
        if mount_invoke_acp_agent_tool is None:
            mount_invoke_acp_agent_tool = should_mount_invoke_acp_agent_tool(agent_id=getattr(self, "agent_id", None))
        try:
            await self._do_setup_external_agents(tools, mount_invoke_acp_agent_tool=mount_invoke_acp_agent_tool)
        except Exception as e:
            logger.warning("External agent setup failed (degraded): %s", e)

    async def _do_setup_external_agents(
        self,
        tools: list[object],
        *,
        mount_invoke_acp_agent_tool: bool = True,
    ) -> None:
        agent_cfgs = await _resolve_external_agent_cfgs(self.external_agents_config)
        if not agent_cfgs:
            return

        from app.services.external_agents.cli_session_store import ChatCliSessionStore

        memory_agent_id = getattr(self, "agent_id", None) or "default"
        fingerprint = _config_fingerprint(agent_cfgs, memory_agent_id=memory_agent_id)
        chat_scope_id = _runtime_pool_scope_id(self)

        async def _build_pool() -> RuntimePool:
            session_store = ChatCliSessionStore(chat_scope_id) if chat_scope_id else None
            return build_runtime_pool(agent_cfgs, memory_agent_id=memory_agent_id, session_store=session_store)

        pool: DelegationPool
        if chat_scope_id:
            from app.services.external_agents.runtime_pool_registry import (
                ChatScopedRuntimePoolFacade,
                get_chat_runtime_pool_registry,
            )

            registry = get_chat_runtime_pool_registry()
            raw_pool = await registry.acquire(
                chat_scope_id,
                fingerprint,
                _build_pool,
            )
            pool = ChatScopedRuntimePoolFacade(raw_pool, chat_scope_id, registry, fingerprint)
            self._runtime_pool_from_registry = True
            self._owned_runtime_pool = None
        else:
            owned_pool = await _build_pool()
            pool = owned_pool
            self._runtime_pool_from_registry = False
            self._owned_runtime_pool = owned_pool

        if pool.available_backends:
            self._runtime_pool = pool

            if mount_invoke_acp_agent_tool:
                from myrm_agent_harness.toolkits import create_invoke_acp_agent_tool

                chat_scope = _runtime_pool_scope_id(self)
                delegate_tool = create_invoke_acp_agent_tool(
                    pool,
                    workspace=self._delegation_workspace(),
                    roots=self._delegation_roots,
                    session_scope=chat_scope,
                    permissions=self._permission_broker(),
                )
                tools.append(delegate_tool)
                logger.info(
                    "invoke_acp_agent loaded (%d backends) [Turn1]",
                    len(pool.available_backends),
                )
            else:
                logger.info(
                    "RuntimePool ready (%d backends), delegate tool skipped [direct-only]",
                    len(pool.available_backends),
                )

    def _delegation_workspace(self) -> str:
        """The directory every delegated turn of this agent starts in, whichever entry started it.

        The chat's declared workspace root (project binding, the chat's own choice or its default sandbox); a run
        with none declared works in the process workspace, as the agent's other tools do.
        """
        if self.declared_allowed_roots:
            return str(self.declared_allowed_roots[0])
        from app.platform_utils.workspace_root import get_workspace_root

        return str(get_workspace_root())

    def _delegation_roots(self) -> tuple[str, ...]:
        """The folders beside the workspace a delegated turn may work in: the writable ones this chat holds right now.

        Asked for at every turn and never kept, because the person grants and takes back folders while the
        conversation goes on (an isolated chat holds its copies here). A folder handed to an agent is one it may write
        in, so a folder granted read-only stays out of its reach: where the agent needs to read it, it asks.
        """
        from myrm_agent_harness.agent.security.session_access import get_session_access_roots

        workspace = os.path.realpath(self._delegation_workspace())
        return tuple(
            root.path for root in get_session_access_roots() if root.writable and os.path.realpath(root.path) != workspace
        )

    def _permission_broker(self) -> PermissionBroker:
        """Who decides when a delegated agent asks to do something: the person in this chat, through its approvals."""
        from app.services.external_agents.permission_broker import ChatPermissionBroker

        return ChatPermissionBroker(
            agent_id=getattr(self, "agent_id", None) or "default",
            chat_id=getattr(self, "chat_id", None),
            workspace=self._delegation_workspace(),
            rules=self._permission_rules(),
        )

    def _permission_rules(self) -> ChatPermissionRules | None:
        """The standing answers the person gave in this chat, which the broker applies before asking them again.

        A run with no chat to keep them on, and an incognito chat (which keeps nothing), has none. They judge file
        writes by the security configuration this chat runs under, and the folders it holds at the time of each request.
        """
        chat_id = getattr(self, "chat_id", None)
        security = getattr(self, "_merged_security_config", None)
        if not chat_id or security is None or getattr(self, "incognito_mode", False):
            return None
        from app.services.external_agents.permission_rules import ChatPermissionRules

        workspace = self._delegation_workspace()
        return ChatPermissionRules(
            chat_id=chat_id,
            workspace=workspace,
            roots=lambda: (workspace, *self._delegation_roots()),
            security=security,
        )

    async def _ensure_runtime_pool(self) -> None:
        """Initialize RuntimePool without creating the full LangChain Agent.

        Used by direct-delegate mode to set up external agent backends
        before the full Agent initialization.
        """
        if self._runtime_pool is not None:
            return
        try:
            tools: list[object] = []
            await self._do_setup_external_agents(tools, mount_invoke_acp_agent_tool=False)
        except Exception as e:
            logger.warning("RuntimePool init for direct delegate failed: %s", e)

    async def _direct_delegate_stream(
        self,
        agent_name: str,
        query: object,
        *,
        cancel_token: CancellationToken | None = None,
        history: HistoryProvider | None = None,
    ) -> AsyncGenerator[dict[str, object]]:
        """Stream one turn of an external agent straight to the frontend, bypassing the LangChain Agent.

        The turn continues the agent's session of this chat, the one the delegate tool names for the same agent
        and chat. The turn's images are staged as files the CLI can read for the length of the turn; they are
        removed once the turn stream is closed, which has stopped the external process by then. ``history`` gives
        the chat's earlier messages to a session that starts fresh.
        """
        from myrm_agent_harness.toolkits.acp.types import delegation_session_id

        from app.services.external_agents.delegation import delegation_prompt, stage_images, stream_direct_delegate

        assert self._runtime_pool is not None
        async with stage_images(query) as staged:
            turn = stream_direct_delegate(
                self._runtime_pool,
                agent_name,
                delegation_prompt(staged.query, self.quote),
                session_id=delegation_session_id(agent_name, _runtime_pool_scope_id(self)),
                workspace=self._delegation_workspace(),
                roots=self._delegation_roots(),
                images=staged.paths,
                permissions=self._permission_broker(),
                history=history,
                cancel_token=cancel_token,
                locale=self.locale or "en",
            )
            async with aclosing(turn) as events:
                async for event in events:
                    yield event
