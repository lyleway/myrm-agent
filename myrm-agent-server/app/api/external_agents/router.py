"""External agent subscription-auth endpoints.

GUI-driven authentication for delegated CLI agents (Codex / Claude Code /
Gemini / Qwen): list the agents the app can offer (the catalog: each agent's contract, nothing detected), query
login status for badges, describe the
login the user runs in a terminal of their own and say whether it
has been made, or log out (through the CLI itself, which alone can remove a login it keeps
outside its home). Mounted globally since subscription auth is an agent-config concern, not channel
management. The host never takes a credential: the CLI makes the login and the host only reads who
is logged in. A login is the user's own subscription on the host, so it is refused where the host is
not the user's machine (a managed sandbox runs delegated CLIs on an API key); status and logout stay
available so a leftover credential can be removed. Terminal login and logout act on the login in the
CLI's own home, or on the one of a named account when the request names one (the accounts themselves
are managed by ``accounts_router``, mounted under ``/accounts``). The conversations the agents saved on this machine are
listed and brought into chats by ``sessions_router``, mounted under ``/sessions``. The standing permission rules a person
gave in a chat are listed and taken back by ``rules_router``, mounted under ``/permission-rules``.

[INPUT]
- myrm_agent_harness.toolkits.acp.auth (POS: ACP subscription auth subsystem)
- myrm_agent_harness.toolkits.acp.core.backend_detector::BackendDetector (POS: CLI backend detection)
- myrm_agent_harness.toolkits.acp.drivers::all_drivers, driver_for, known_backends (POS: The contract of every known agent: its login, install, launch, transport and permission facts)
- myrm_agent_harness.toolkits.acp.toolchains::managed_install_supported (POS: whether the managed install runs on this host)
- app.api.external_agents._deploy_capability::require_subscription_login_capability, require_backend_allowed (POS: subscription login gate, the gate of an agent the deployment does not run)
- app.api.external_agents._account_scope::account_env, resolve_account (POS: the account a request names)
- app.api.external_agents.accounts_router::router (POS: named account endpoints)
- app.api.external_agents.sessions_router::router (POS: saved-session endpoints)
- app.api.external_agents.rules_router::router (POS: standing permission rule endpoints)
- app.services.external_agents.deployment_policy::blocked_backend (POS: whether the deployment runs an agent, for the status rows and the catalog)
- app.services.external_agents.login_state::login_state, detected_executable (POS: what the CLI says about the login in one home, and which CLI that is)
- app.services.external_agents.logout::log_out_of_home (POS: logout through the CLI, shared with account removal)
- app.platform_utils.deployment_capabilities::get_deployment_capabilities (POS: deploy-mode capability flags)

[OUTPUT]
- router: external agent auth endpoints under /external-agents

[POS]
外部 Agent 订阅鉴权 HTTP API 层。让用户在自己的机器上用自有订阅驱动外部 CLI；宿主从不经手凭据；托管部署不开放登录。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.external_agents._account_scope import account_env, resolve_account
from app.api.external_agents._deploy_capability import require_backend_allowed, require_subscription_login_capability
from app.api.external_agents.accounts_router import router as accounts_router
from app.api.external_agents.rules_router import router as rules_router
from app.api.external_agents.sessions_router import router as sessions_router
from app.platform_utils.deployment_capabilities import get_deployment_capabilities
from app.services.external_agents.deployment_policy import blocked_backend
from app.services.external_agents.login_state import detected_executable, login_state
from app.services.external_agents.logout import log_out_of_home

logger = logging.getLogger(__name__)

router = APIRouter()
router.include_router(accounts_router, prefix="/accounts")
router.include_router(rules_router, prefix="/permission-rules")
router.include_router(sessions_router, prefix="/sessions")


_ACCOUNT_DESCRIPTION = "Named account to act on; omitted: the login in the CLI's own home"


class ExternalAgentTerminalLoginRequest(BaseModel):
    backend: str = Field(..., min_length=1)
    account: str | None = Field(default=None, description=_ACCOUNT_DESCRIPTION)
    remote: bool = Field(
        default=False,
        description="The browser that signs in is on another machine than this server, so the command is the login that works from there",
    )


class ExternalAgentLogoutRequest(BaseModel):
    backend: str = Field(..., min_length=1)
    account: str | None = Field(default=None, description=_ACCOUNT_DESCRIPTION)


@router.get("/auth/status")
async def external_agent_auth_status() -> dict[str, object]:
    """Report install + login state for every known backend via fresh detection.

    The login state is what each CLI says about itself where it can say it (Claude Code keeps its login in the
    macOS Keychain, which no credential-file check sees); a CLI without a status command is judged by its file.
    An agent the deployment does not run is never started: its row says it is absent and not available, and
    whether a login is left in its files. Each row also says whether this host installs the agent itself
    (``managedInstall``; a Windows host does not) and the npm command a person runs where it does not
    (``installCommand``).
    """
    from myrm_agent_harness.toolkits.acp.auth import CredentialStore
    from myrm_agent_harness.toolkits.acp.core.backend_detector import BackendDetector
    from myrm_agent_harness.toolkits.acp.drivers import driver_for, known_backends
    from myrm_agent_harness.toolkits.acp.toolchains import managed_install_supported

    capabilities = get_deployment_capabilities()
    managed_install = managed_install_supported()
    blocked = {name for name in known_backends() if blocked_backend(name) is not None}
    detector = BackendDetector()
    detected = {b.name: b for b in await detector.detect(include_version=True, refresh=True)}
    # The login of an agent the deployment does not run is only read from its files, so that a login left there can still
    # be seen and removed.
    probed = [name for name in known_backends() if name not in blocked]
    states = dict(
        zip(
            probed,
            await asyncio.gather(*(login_state(name, detected[name].path if name in detected else None) for name in probed)),
            strict=True,
        )
    )
    store = CredentialStore()

    backends: list[dict[str, object]] = []
    for name in known_backends():
        profile = driver_for(name)
        if profile is None:
            continue
        available = name not in blocked
        found = detected.get(name) if available else None
        state = states[name] if available else store.state(name)
        backends.append(
            {
                "backend": name,
                "installed": found is not None,
                "path": found.path if found else None,
                "version": found.version if found else None,
                "authenticated": state.authenticated,
                "authStatus": state.status.value,
                "transport": profile.transport,
                "subscriptionLoginAllowed": capabilities.allows_subscription_login,
                "availableInDeployment": available,
                "managedInstall": managed_install,
                "installCommand": f"npm install -g {' '.join(profile.install_packages)}",
            }
        )
    return {"backends": backends}


@router.get("/catalog")
async def external_agent_catalog() -> dict[str, object]:
    """The agents the app can offer, as their contracts say: what each is called, how it is driven, whether this
    deployment runs it, and the name and description an agent added from it starts with; ``asksBeforeActing`` is derived from the contract's ask proof (``acp_no_ask_proof``).

    Nothing is detected or started, so the answer is immediate and does not depend on what is installed or logged in
    (that is ``/auth/status``); the settings screen holds no list of agents of its own and builds its add form from this.
    """
    from myrm_agent_harness.toolkits.acp.drivers import all_drivers

    return {
        "agents": [
            {
                "backend": spec.backend,
                "title": spec.title,
                "defaultName": spec.default_name,
                "description": spec.description,
                "transport": spec.transport,
                "mcpNeedsTrustedFolder": spec.mcp_needs_trusted_folder,
                "asksBeforeActing": not spec.acp_no_ask_proof,
                "availableInDeployment": blocked_backend(spec.backend) is None,
            }
            for spec in all_drivers()
        ]
    }


@router.post("/install/{backend}", dependencies=[Depends(require_backend_allowed)])
async def external_agent_install(backend: str) -> StreamingResponse:
    """Install an external agent CLI into the isolated toolchain.

    ``success`` is sent only after the toolchain has seen the installed CLI start; any other ending is an ``error``.
    An agent the deployment does not run (``blocked_external_backends``) is refused before anything is downloaded.
    """
    from myrm_agent_harness.toolkits.acp.core.backend_detector import BackendDetector
    from myrm_agent_harness.toolkits.acp.toolchains import IsolatedToolchainManager, ToolchainError

    manager = IsolatedToolchainManager()

    async def event_stream() -> AsyncIterator[str]:
        try:
            async for msg in manager.install_backend(backend):
                yield f"data: {json.dumps({'type': 'progress', 'message': msg})}\n\n"
            yield f"data: {json.dumps({'type': 'success', 'message': 'Installation complete'})}\n\n"
        except ToolchainError as exc:
            logger.warning("external_agent_install_failed backend=%s reason=%s", backend, exc)
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"
        except Exception as exc:
            logger.error("external_agent_install_crashed backend=%s", backend, exc_info=True)
            yield f"data: {json.dumps({'type': 'error', 'message': f'Installation failed: {exc}'})}\n\n"
        finally:
            BackendDetector().invalidate_cache()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/auth/terminal-login", dependencies=[Depends(require_subscription_login_capability)])
async def external_agent_terminal_login(body: ExternalAgentTerminalLoginRequest) -> dict[str, object]:
    """The login the user runs in a terminal of their own, spelled for each shell, and whether it has been made yet.

    The CLI runs there, so no credential passes through this server. Asking again is how the user learns that the
    login finished: ``authenticated`` is what the CLI itself reports about the login in that home. The account the
    request names is made first when the agent has none of that name.
    """
    from myrm_agent_harness.toolkits.acp.auth import default_shell, terminal_login
    from myrm_agent_harness.toolkits.acp.drivers import driver_for

    profile = driver_for(body.backend)
    if profile is None:
        raise HTTPException(status_code=400, detail=f"Unknown external agent backend: {body.backend}")
    executable = await detected_executable(profile.backend)
    if executable is None:
        raise HTTPException(status_code=409, detail=f"{profile.backend} is not installed")
    account = resolve_account(profile.backend, body.account, create=True)
    state = await login_state(profile.backend, executable, account)
    login = terminal_login(profile, executable, account_home=account.home if account is not None else None, remote=body.remote)
    return {
        "backend": profile.backend,
        "account": body.account,
        "authenticated": state.authenticated,
        "authStatus": state.status.value,
        "defaultShell": default_shell(),
        "commands": login.commands(),
    }


@router.post("/auth/logout")
async def external_agent_auth_logout(
    body: ExternalAgentLogoutRequest,
) -> dict[str, object]:
    """Log a backend out of its login (the named account's, when one is named) and remove its stored credentials.

    The CLI is asked to log itself out first: a login it keeps outside its home survives the removal of files. The
    answer is what the CLI reports afterwards, so a login that could not be removed is still reported as one.
    """
    env = account_env(body.backend, body.account, create=False)
    try:
        state = await log_out_of_home(body.backend, env if env is not None else os.environ)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "backend": state.backend,
        "authenticated": state.authenticated,
        "authStatus": state.status.value,
    }
