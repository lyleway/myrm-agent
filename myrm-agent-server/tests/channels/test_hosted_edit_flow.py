"""A sandbox edits a message it sent through the control plane as the user whose chat it is.

A sandbox of a hosted channel holds no platform credentials: its sends and its edits are requests to the control plane's
egress route, which carries a request out only when it names the tenant it is for. These cases run the real message bus,
the real egress client and the code that asks for an edit (the heartbeat of a silent run, the card of an approval request
that was answered or timed out); only the HTTP boundary is replaced, by a control plane that keeps that refusal, can be made
unavailable or unreachable, and records what it is asked to carry out. A test that replaced the egress client itself could
not see a request the control plane would turn away, or an outage the client does not absorb.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.channels.core.bus import MessageBus
from app.channels.routing.pending_approvals import PendingApproval
from app.channels.routing.router import AgentRouter
from app.channels.routing.router_reassurance import run_reassurance_loop
from app.channels.types import ChannelCapabilities, InboundMessage
from app.services.channels import cp_egress_client
from tests.channels.core.outbound_testkit import ProbeChannel
from tests.support.pending_approvals import asked_in, finished_turn, inbound_message, route_answer, said_by

pytestmark = pytest.mark.asyncio

_HOSTED_CHANNELS = ["feishu", "slack", "discord", "telegram"]
_TENANT = "tenant-1"
_CHAT = "oc_1"
_CARD = "om_card"

Outage = Callable[[httpx.Request], httpx.Response]


def _service_unavailable(request: httpx.Request) -> httpx.Response:
    return httpx.Response(503, text="upstream unavailable")


def _unreachable(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)


_OUTAGES = {"service unavailable": _service_unavailable, "unreachable": _unreachable}


class _ControlPlane:
    """The egress route as the sandbox sees it: a blank tenant is refused, an edit is applied or reported as not applied.

    The requests named in ``outages`` (by number, the first being 1) meet an outage instead of an answer.
    """

    def __init__(self) -> None:
        self.requests: list[dict[str, str | None]] = []
        self.applies_edits = True
        self.outages: dict[int, Outage] = {}
        self._sent = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        if (outage := self.outages.get(len(self.requests))) is not None:
            return outage(request)
        if not body["tenant_id"]:
            return httpx.Response(422, json={"detail": "tenant_id must not be empty"})
        if body["update_message_id"]:
            applied = body["update_message_id"] if self.applies_edits else None
            return httpx.Response(200, json={"status": "sent", "message_id": applied})
        self._sent += 1
        return httpx.Response(200, json={"status": "sent", "message_id": f"om_{self._sent}"})

    def calls(self) -> list[tuple[str | None, str | None]]:
        """What each request asked for whom: the id of the message it edits (``None`` for a new message) and the tenant."""
        return [(request["update_message_id"], request["tenant_id"]) for request in self.requests]


@pytest.fixture
def control_plane() -> Iterator[_ControlPlane]:
    """A sandbox instance whose egress client talks to ``_ControlPlane`` instead of the network."""
    plane = _ControlPlane()
    real_client = httpx.AsyncClient

    def client_over_plane(**options: float) -> httpx.AsyncClient:
        return real_client(transport=httpx.MockTransport(plane.handle), **options)

    with (
        patch.object(cp_egress_client.settings.control_plane, "url", "https://cp.example"),
        patch.dict("os.environ", {"CONTROL_PLANE_TELEMETRY_TOKEN": "token", "SANDBOX_ID": "sandbox-1"}),
        patch.object(cp_egress_client, "get_deployment_capabilities", return_value=SimpleNamespace(is_sandbox_instance=True)),
        patch.object(cp_egress_client, "httpx", SimpleNamespace(AsyncClient=client_over_plane)),
    ):
        yield plane


@pytest.fixture
def bus(control_plane: _ControlPlane) -> Iterator[MessageBus]:
    """A real bus; what a router sends to the chat as a new message is recorded on ``publish_outbound``, not queued."""
    hosted_bus = MessageBus()
    with patch.object(hosted_bus, "publish_outbound", AsyncMock()):
        yield hosted_bus


def _register_hosted_channel(bus: MessageBus, name: str) -> ProbeChannel:
    """The channel object a sandbox keeps for a hosted channel: it can edit, yet nothing goes out through it."""
    channel = ProbeChannel(capabilities=ChannelCapabilities(edit=True))
    channel.name = name
    bus.register_channel(channel)
    return channel


def _router_over(bus: MessageBus) -> AgentRouter:
    """A real router on ``bus``; its session gate only records the runs it is asked to start."""
    router = AgentRouter(bus=bus, pairing_store=MagicMock(), agent_executor=MagicMock())
    router._resolve_topic = AsyncMock(return_value=None)
    router._gate.submit = MagicMock()
    return router


def _asked(channel: str = "feishu") -> PendingApproval:
    """The approval request ``ou_1`` asked in a direct chat of a hosted channel, whose card is ``_CARD``."""
    return asked_in(channel, _CHAT, sender_id="ou_1", user_id=_TENANT, card_message_id=_CARD)


async def _silent_run(bus: MessageBus, channel: str) -> None:
    """A run that says nothing for as long as the heartbeat loop lets it: three heartbeats, ``interval`` seconds apart."""
    msg = InboundMessage(channel=channel, sender_id="ou_1", chat_id=_CHAT, content="build it", user_id=_TENANT)
    quiet_since_the_start = {"last_activity": 0.0, "step_count": 3, "current_stage": "shell"}
    await run_reassurance_loop(bus, msg, _CHAT, quiet_since_the_start, interval=0.01, max_count=3)


@pytest.mark.parametrize("channel", _HOSTED_CHANNELS)
async def test_a_silent_run_keeps_one_heartbeat_message_up_to_date_as_the_user(
    bus: MessageBus, control_plane: _ControlPlane, channel: str
) -> None:
    local_channel = _register_hosted_channel(bus, channel)

    await _silent_run(bus, channel)

    assert control_plane.calls() == [(None, _TENANT), ("om_1", _TENANT), ("om_1", _TENANT)]
    assert {request["channel_type"] for request in control_plane.requests} == {channel}
    assert local_channel.sent == []


async def test_a_heartbeat_the_platform_does_not_apply_is_followed_by_a_new_message(
    bus: MessageBus, control_plane: _ControlPlane
) -> None:
    _register_hosted_channel(bus, "feishu")
    control_plane.applies_edits = False

    await _silent_run(bus, "feishu")

    new, edit_of_first, edit_of_second = (None, _TENANT), ("om_1", _TENANT), ("om_2", _TENANT)
    assert control_plane.calls() == [new, edit_of_first, new, edit_of_second, new]


@pytest.mark.parametrize("outage", _OUTAGES.values(), ids=_OUTAGES)
async def test_a_heartbeat_edit_lost_to_an_outage_is_followed_by_a_new_message(
    bus: MessageBus, control_plane: _ControlPlane, outage: Outage
) -> None:
    _register_hosted_channel(bus, "feishu")
    control_plane.outages = {2: outage}  # the first edit

    await _silent_run(bus, "feishu")

    new, edit_of_first, edit_of_second = (None, _TENANT), ("om_1", _TENANT), ("om_2", _TENANT)
    assert control_plane.calls() == [new, edit_of_first, new, edit_of_second]


async def test_an_edit_that_names_no_user_is_not_applied(bus: MessageBus, control_plane: _ControlPlane) -> None:
    applied = await bus.edit_channel_message("feishu", _CHAT, "om_1", "still running", user_id="")

    assert applied is False
    assert control_plane.calls() == [("om_1", "")]


async def test_an_edit_is_not_applied_when_the_sandbox_has_no_control_plane_address(
    bus: MessageBus, control_plane: _ControlPlane
) -> None:
    with patch.object(cp_egress_client.settings.control_plane, "url", ""):
        applied = await bus.edit_channel_message("feishu", _CHAT, "om_1", "still running", user_id=_TENANT)

    assert applied is False
    assert control_plane.requests == []


async def _answer_the_approval_asked_in(router: AgentRouter, channel: str) -> None:
    """``ou_1`` asked an approval request in a direct chat of ``channel`` and now answers it with ``/approve``."""
    state_key = f"{channel}:{_CHAT}"
    router._pending_approvals.register(state_key, _asked(channel), None)
    router._active_tasks[state_key] = finished_turn("ou_1", channel=channel, chat_id=_CHAT)
    answer = dataclasses.replace(inbound_message("/approve"), channel=channel, chat_id=_CHAT, sender_id="ou_1", user_id=_TENANT)
    await route_answer(router, answer)


@pytest.mark.parametrize("channel", _HOSTED_CHANNELS)
async def test_an_approval_answered_in_chat_is_ended_on_its_card_as_the_user_who_asked(
    bus: MessageBus, control_plane: _ControlPlane, channel: str
) -> None:
    router = _router_over(bus)

    await _answer_the_approval_asked_in(router, channel)

    assert control_plane.calls() == [(_CARD, _TENANT)]
    assert said_by(bus) == []
    router._gate.submit.assert_called_once()


@pytest.mark.parametrize("outage", _OUTAGES.values(), ids=_OUTAGES)
async def test_an_approval_answered_during_an_outage_still_resumes_the_run(
    bus: MessageBus, control_plane: _ControlPlane, outage: Outage
) -> None:
    router = _router_over(bus)
    control_plane.outages = {1: outage}  # the edit of the card

    await _answer_the_approval_asked_in(router, "feishu")

    assert control_plane.calls() == [(_CARD, _TENANT)]
    router._gate.submit.assert_called_once()


@pytest.mark.parametrize(("applies_edits", "notices"), [(True, 0), (False, 1)])
async def test_an_approval_that_times_out_is_ended_on_its_card_or_by_a_notice_to_the_user_who_asked(
    bus: MessageBus, control_plane: _ControlPlane, applies_edits: bool, notices: int
) -> None:
    control_plane.applies_edits = applies_edits
    router = _router_over(bus)

    await router._resume_after_approval_timeout(f"feishu:{_CHAT}", _asked(), {"decision": "reject"})

    assert control_plane.calls() == [(_CARD, _TENANT)]
    assert len(said_by(bus)) == notices
    assert all(call.args[0].user_id == _TENANT for call in bus.publish_outbound.call_args_list)
    router._gate.submit.assert_called_once()
