"""Channel connection test endpoints.

[INPUT]
- api.channels.connection_probes::router, safe_err_msg (POS: probes for the hosted messaging platforms, error text)
- api.channels.schemas::*TestRequest, *TestResponse (POS: request and response models of the channel API)
- api.channels.external_agent_schemas::ExternalAgentTestRequest, ExternalAgentTestResponse (POS: the external-agent check's request and verdict)

[OUTPUT]
- router: ``POST /{channel}/test`` for every channel, ``POST /test-inbound`` and ``POST /external-agents/test``

[POS]
Channel connection test routes. Each probe checks the credentials of the settings form against the live service, so
the page can tell the user at once whether they work. The probes for the hosted messaging platforms live in
``connection_probes``; this module mounts them and keeps the mail, Twilio voice and SMS, Signal, BlueBubbles and IRC
probes, the external-agent probe and the simulated inbound message.
"""

from __future__ import annotations

import asyncio
import imaplib
import shlex
import shutil
import ssl

from fastapi import APIRouter

from app.api.channels.connection_probes import router as bot_platforms_router
from app.api.channels.connection_probes import safe_err_msg
from app.api.channels.external_agent_schemas import ExternalAgentTestRequest, ExternalAgentTestResponse
from app.api.channels.schemas import (
    ChannelTestResponse,
    EmailTestRequest,
    IMessageTestRequest,
    IRCTestRequest,
    ReasonedTestResponse,
    SignalTestRequest,
    SMSTestRequest,
    TestInboundRequest,
    VoiceTestRequest,
)

router = APIRouter()
router.include_router(bot_platforms_router)

# Seconds the settings page waits on a mail server that does not answer, in line with the other connectivity probes.
_IMAP_TEST_TIMEOUT = 10

# Seconds a command-line agent has to print its version before the check gives up on it.
_VERSION_TIMEOUT_SECONDS = 10

# Wire code the settings page turns into localized text (``channels.testReasons``): the mail server's certificate was
# not accepted, which a user fixes at the server address or the trust store, not in the credentials.
_EMAIL_CERT_REJECTED = "EMAIL_CERT_REJECTED"


@router.post("/test-inbound", status_code=202)
async def test_inbound(
    body: TestInboundRequest,
) -> dict[str, str]:
    """Inject a simulated inbound message for testing."""
    from app.channels.types import InboundMessage
    from app.core.channel_bridge import channel_gateway

    msg = InboundMessage(
        channel=body.channel,
        sender_id=body.sender_id,
        content=body.content,
        chat_id=body.sender_id,
    )
    await channel_gateway.bus._handle_inbound(msg)
    return {"status": "queued"}


@router.post("/email/test", response_model=ReasonedTestResponse, response_model_exclude_none=True)
async def email_test_connection(
    body: EmailTestRequest,
) -> ReasonedTestResponse:
    """Test IMAP connectivity."""

    def _check() -> ReasonedTestResponse:
        try:
            conn = imaplib.IMAP4_SSL(
                body.imap_host,
                body.imap_port,
                ssl_context=ssl.create_default_context(),
                timeout=_IMAP_TEST_TIMEOUT,
            )
            conn.login(body.username, body.password)
            conn.noop()
            conn.logout()
            return ReasonedTestResponse(ok=True, message="IMAP connection successful")
        except ssl.SSLCertVerificationError as e:
            return ReasonedTestResponse(ok=False, message=safe_err_msg(e), reason=_EMAIL_CERT_REJECTED)
        except Exception as e:
            return ReasonedTestResponse(ok=False, message=safe_err_msg(e))

    return await asyncio.to_thread(_check)


@router.post("/voice/test", response_model=ChannelTestResponse)
async def voice_test_connection(
    body: VoiceTestRequest,
) -> ChannelTestResponse:
    """Test Twilio API connectivity."""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=10) as http:
            resp = await http.get(
                f"https://api.twilio.com/2010-04-01/Accounts/{body.account_sid}.json",
                auth=(body.account_sid, body.auth_token),
            )
            ok = resp.status_code == 200
            return ChannelTestResponse(
                ok=ok,
                message="Connection successful" if ok else f"HTTP {resp.status_code}",
            )
    except Exception as e:
        return ChannelTestResponse(ok=False, message=safe_err_msg(e))


@router.post("/sms/test", response_model=ChannelTestResponse)
async def sms_test_connection(
    body: SMSTestRequest,
) -> ChannelTestResponse:
    """Test Twilio SMS connectivity by verifying account and phone number ownership."""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=10) as http:
            resp = await http.get(
                f"https://api.twilio.com/2010-04-01/Accounts/{body.account_sid}.json",
                auth=(body.account_sid, body.auth_token),
            )
            if resp.status_code != 200:
                return ChannelTestResponse(ok=False, message=f"HTTP {resp.status_code}")
            numbers_resp = await http.get(
                f"https://api.twilio.com/2010-04-01/Accounts/{body.account_sid}"
                f"/IncomingPhoneNumbers.json?PhoneNumber={body.phone_number}",
                auth=(body.account_sid, body.auth_token),
            )
            if numbers_resp.status_code == 200:
                data = numbers_resp.json()
                phones = data.get("incoming_phone_numbers", [])
                if phones:
                    return ChannelTestResponse(ok=True, message="Connection successful")
                return ChannelTestResponse(
                    ok=False,
                    message=f"Phone number {body.phone_number} not found in account",
                )
            return ChannelTestResponse(ok=True, message="Connection successful (phone check skipped)")
    except Exception as e:
        return ChannelTestResponse(ok=False, message=safe_err_msg(e))


@router.post("/signal/test", response_model=ChannelTestResponse)
async def signal_test_connection(
    body: SignalTestRequest,
) -> ChannelTestResponse:
    """Test Signal CLI REST API connectivity."""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=10) as http:
            resp = await http.get(f"{body.api_url.rstrip('/')}/v1/about")
            ok = resp.status_code == 200
            return ChannelTestResponse(
                ok=ok,
                message="Connection successful" if ok else f"HTTP {resp.status_code}",
            )
    except Exception as e:
        return ChannelTestResponse(ok=False, message=safe_err_msg(e))


@router.post("/imessage/test", response_model=ChannelTestResponse)
async def imessage_test_connection(
    body: IMessageTestRequest,
) -> ChannelTestResponse:
    """Test BlueBubbles API connectivity."""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=10) as http:
            resp = await http.get(
                f"{body.api_url.rstrip('/')}/api/v1/server/info",
                params={"password": body.password},
            )
            ok = resp.status_code == 200
            if ok:
                try:
                    payload = resp.json()
                    data = payload.get("data", {}) if isinstance(payload, dict) else {}
                    if isinstance(data, dict):
                        p_api = bool(data.get("private_api"))
                        h_conn = bool(data.get("helper_connected"))
                        message = (
                            f"Connection successful (Private API: {'enabled' if p_api else 'disabled'}, "
                            f"Helper: {'connected' if h_conn else 'disconnected'})"
                        )
                    else:
                        message = "Connection successful"
                except Exception:
                    message = "Connection successful"
            else:
                message = f"HTTP {resp.status_code}"
            return ChannelTestResponse(
                ok=ok,
                message=message,
            )
    except Exception as e:
        return ChannelTestResponse(ok=False, message=safe_err_msg(e))


@router.post("/irc/test", response_model=ChannelTestResponse)
async def irc_test_connection(
    body: IRCTestRequest,
) -> ChannelTestResponse:
    """Test IRC server TCP connectivity."""
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(body.server, body.port),
            timeout=10,
        )
        writer.close()
        await writer.wait_closed()
        return ChannelTestResponse(
            ok=True,
            message=f"TCP connection to {body.server}:{body.port} successful",
        )
    except Exception as e:
        return ChannelTestResponse(ok=False, message=safe_err_msg(e))


@router.post("/external-agents/test", response_model=ExternalAgentTestResponse, response_model_exclude_none=True)
async def test_external_agent(body: ExternalAgentTestRequest) -> ExternalAgentTestResponse:
    """Whether the external agent of this entry can take a turn here, judged the way a turn judges it.

    An ACP agent is started and asked for a session, as a turn starts it. A command-line or app-server agent starts its
    turn without a handshake, so its command is only looked for on the PATH and asked for its version.
    """
    from myrm_agent_harness.api.delegation import PreflightOutcome, preflight

    from app.ai_agents.general_agent.external_agents_runtime_config import runtime_configs
    from app.services.external_agents.deployment_policy import blocked_backend

    if (blocked := blocked_backend(body.command)) is not None:
        return ExternalAgentTestResponse(
            ok=False, message=f"{blocked} is not run in this deployment", reason="BLOCKED_IN_DEPLOYMENT"
        )
    # The check judges the entry whether or not it is switched on: it is what a user runs before switching one on.
    config = runtime_configs([{**body.model_dump(by_alias=True), "enabled": True}]).get(body.name)
    if config is None:
        return ExternalAgentTestResponse(
            ok=False, message="The saved settings of this agent cannot run on this machine", reason="UNUSABLE"
        )
    if config.backend_type != "acp":
        return await _found_on_path(body.command)

    result = await preflight(config, body.name)
    ready = result.outcome is PreflightOutcome.READY
    return ExternalAgentTestResponse(
        ok=ready,
        message=result.message or "The agent can take a turn here",
        reason=None if ready else result.outcome.name,
        agent_version=result.agent_version or None,
        login_command=shlex.join(result.sign_in_command) or None,
    )


async def _found_on_path(command: str) -> ExternalAgentTestResponse:
    """A command-line or app-server agent is judged by its command: found on the PATH, and the version it prints."""
    found = shutil.which(command)
    if not found:
        return ExternalAgentTestResponse(ok=False, message=f"Command '{command}' not found in PATH", reason="NOT_FOUND")
    version = await _version_of(found)
    message = f"Found at {found}" + (f" ({version})" if version else "")
    return ExternalAgentTestResponse(ok=True, message=message, agent_version=version)


async def _version_of(executable: str) -> str | None:
    """The first line ``executable --version`` prints, or ``None`` when it prints nothing within the time limit."""
    from myrm_agent_harness.api import EnvInheritPolicy, build_isolated_child_env

    try:
        proc = await asyncio.create_subprocess_exec(
            executable,
            "--version",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=build_isolated_child_env(inherit_policy=EnvInheritPolicy.CORE),
        )
    except OSError:
        return None
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=_VERSION_TIMEOUT_SECONDS)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return None
    lines = stdout.decode("utf-8", errors="replace").strip().splitlines()
    return lines[0].strip() if lines else None
