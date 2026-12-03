"""One agent chat of a live Chrome node: the agent, its chat page, the workspace the model's file tools write into and the turns it is sent.

[INPUT]
- cdp_chat.mcp_ui::McpChatSession (POS: Chat UI session backed by the Chrome DevTools MCP mux owner model)
- cdp_chat.support (POS: Stable import surface of the E2E chat helpers)
- dev_gate.contract::EvaluateIntent (POS: Dev Gate contract SSOT for Chrome MCP E2E orchestration)
- e2e_core.dev_ports::shared_ui_base (POS: Default ports of the user, shared dev and isolated stacks)
- tests.support.chrome_mcp_e2e (POS: Shared real-Chrome MCP helpers for formal UI E2E tests)
- tests.support.chrome_openapi_fail_loud_e2e::apply_agent_from_e2e_api_js (POS: Shared Chrome E2E helpers for OpenAPI fail-loud chat assertions)
- tests.support.chrome_revert_live_page (POS: Page scripts of the live revert and rewind flows)
- tests.support.e2e_lite_model_pin::pin_lite_model_for_e2e (POS: Pin LITE_MODEL from .env.test for LIVE Chrome E2E)
- tests.support.e2e_provider_seed::seed_live_e2e_providers (POS: Shared LIVE Chrome E2E provider-seed SSOT)
- tests.support.e2e_runtime_guard::E2EResourceLedger, heartbeat_once (POS: LIVE Chrome E2E runtime guard)
- tests.support.hitl_live_e2e::pin_private_hitl_mode (POS: Shared HITL pin + probe helpers for LIVE chrome / HTTP E2E)

[OUTPUT]
- LiveAgentChat: creates the node's agent (one that asks before it changes a file when ``approval`` is set), opens a chat of that agent in
  a page, sends the chat's first turn, reloads the chat's route and keeps the node's trace log
- assert_chat_on_agent(): the stored chat names the agent it ran on
- FILE_STEPS_AGENT_PROMPT: the agent instruction for nodes whose turns name each file tool call
- seed_workspace_file() / text_of() / touch_progress(): the file the chat's workspace starts with, a file's text, a progress beat

[POS]
One agent chat of a LIVE Chrome node: it seeds the providers, creates the node's agent, opens a chat of that agent in a page, sends the
first turn and reloads the chat's route. A flow file on top of it only declares its scenario and what it checks.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from e2e_core.dev_ports import shared_ui_base

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.mcp_ui import McpChatSession  # noqa: E402
from cdp_chat.support import (  # noqa: E402
    e2e_runtime_bootstrap_apply_js,
    ensure_e2e_yolo_mode,
    get_e2e_api_url,
    wait_e2e_provider_ready,
)
from dev_gate.contract import EvaluateIntent  # noqa: E402

from tests.support.chrome_mcp_e2e import get_e2e_ui_url, http_json, open_mcp_page, prepare_e2e_ui_session  # noqa: E402
from tests.support.chrome_openapi_fail_loud_e2e import apply_agent_from_e2e_api_js  # noqa: E402
from tests.support.chrome_revert_live_page import (  # noqa: E402
    AGENT_READY_JS,
    ENSURE_CHAT_SESSION_JS,
    evaluate,
    poll_until_ready,
)
from tests.support.e2e_lite_model_pin import pin_lite_model_for_e2e  # noqa: E402
from tests.support.e2e_provider_seed import seed_live_e2e_providers  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger, heartbeat_once  # noqa: E402
from tests.support.hitl_live_e2e import pin_private_hitl_mode  # noqa: E402

try:
    from e2e_session_runtime.lifecycle import touch_wall_progress
except ImportError:  # pragma: no cover - lib on PYTHONPATH in e2e only

    def touch_wall_progress(*, current_node: str | None = None) -> None:
        del current_node


BASE_URL = os.getenv("E2E_UI_BASE", shared_ui_base()).rstrip("/")

# The agent's own security rule that makes every file_write_tool and file_edit_tool call (both are the file_write permission) ask first;
# the automatic reviewer is off so no call is answered without the person.
_ASK_BEFORE_FILE_CHANGES: dict[str, object] = {"permissions": {"file_write": "ask"}, "autoModeEnabled": False}

FILE_STEPS_AGENT_PROMPT = (
    "You change workspace files with file_read_tool, file_write_tool and file_edit_tool. Follow the user's steps in order, one tool "
    "call per step, with the exact paths and text. Reply with the token the user names after the last call succeeded."
)

_MAX_PAGE_ATTEMPTS = 2


def touch_progress(node: str) -> None:
    try:
        touch_wall_progress(current_node=node)
        heartbeat_once()
    except Exception:  # pragma: no cover - infra jitter resilience
        pass


def seed_workspace_file(api_url: str, chat_id: str) -> Path:
    """Writes batch_edit_e2e.txt into the chat's workspace; the files the model creates live next to it."""
    seeded = http_json("POST", f"{api_url}/api/v1/chats/test/seed-file-edit-batch-workspace?chat_id={chat_id}")
    assert isinstance(seeded, dict)
    assert str(seeded.get("chat_id")) == chat_id
    seed_path = Path(str(seeded["file_path"]))
    assert seed_path.is_file(), seeded
    return seed_path


def text_of(file_path: Path) -> str:
    return file_path.read_text(encoding="utf-8") if file_path.exists() else "<missing>"


def assert_chat_on_agent(api_base: str, chat_id: str, agent_id: str) -> None:
    """Fails unless the stored chat names ``agent_id``: a chat the page left on the default agent runs without the agent's rules."""
    detail = http_json("GET", f"{api_base}/api/v1/chats/{chat_id}")
    data = detail.get("data") if isinstance(detail, dict) else None
    chat = data.get("chat") if isinstance(data, dict) else None
    assert isinstance(chat, dict), f"chat {chat_id} has no stored detail: {detail!r}"
    assert chat.get("agent_id") == agent_id, (
        f"the turn ran on agent {chat.get('agent_id')!r}, not on the node's agent {agent_id!r}"
    )


class LiveAgentChat:
    """The agent, page and chat of one live node, with the node's trace log.

    The chat runs on the node's agent: ``open_chat`` puts the agent on the page and ``send_first_turn`` checks that the stored chat names it.
    ``approval`` makes the agent ask before it changes a file: YOLO is off on the node's own backend, the agent's own security rule
    asks before every file write or edit, and the node presses Approve.
    """

    def __init__(self, name: str, ledger: E2EResourceLedger, *, approval: bool = False) -> None:
        self.ledger = ledger
        self.approval = approval
        # The node's agent; ``run`` creates it before the page opens.
        self.agent_id = ""
        self.api_base = get_e2e_api_url()
        self.ui_base = get_e2e_ui_url()
        self.trace_log = Path(f"/tmp/live_agent_trace_{name}.log")
        self.trace_log.unlink(missing_ok=True)
        # Once a model turn has started, a failed page is not retried: the retry only spends the body budget again.
        self.turn_sent = False

    def trace(self, stage: str, detail: str = "") -> None:
        try:
            with self.trace_log.open("a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%H:%M:%S')} [{stage}] {detail}\n")
        except OSError:  # pragma: no cover - diagnostic only
            pass

    def _create_agent(self, *, label: str, system_prompt: str) -> str:
        created = http_json(
            "POST",
            f"{self.api_base}/api/v1/user-agents",
            {
                "name": f"{label} {uuid.uuid4().hex[:8]}",
                "description": f"Chrome LIVE E2E agent: {label}",
                "system_prompt": system_prompt,
                "skill_ids": [],
                "mcp_ids": [],
                "enabled_builtin_tools": ["code_execute"],
                "security_overrides": _ASK_BEFORE_FILE_CHANGES
                if self.approval
                else {"yoloModeEnabled": True, "yolo_mode_enabled_at": time.time()},
            },
        )
        assert isinstance(created, dict)
        data = created.get("data")
        agent_id = data.get("id") if isinstance(data, dict) else created.get("id")
        assert isinstance(agent_id, str) and agent_id
        return agent_id

    @staticmethod
    async def _apply_bootstrap(chat: McpChatSession) -> None:
        bootstrap_js = e2e_runtime_bootstrap_apply_js()
        if not bootstrap_js:
            await chat.ensure_e2e_api_base_binding()
            return
        result = await evaluate(chat, bootstrap_js, intent=EvaluateIntent.AGENT_SUBMIT)
        if result.get("ok") is not True:
            raise RuntimeError(f"E2E runtime bootstrap failed: {result}")

    async def run(self, *, label: str, system_prompt: str, flow: Callable[[McpChatSession], Awaitable[None]]) -> None:
        """Seeds the runtime's providers, creates the node's agent and runs ``flow`` in a page of it.

        A private or isolated runtime starts without providers and with onboarding open, so the node completes both itself.
        A page that fails before the first turn is sent gets one more try.
        """
        prepare_e2e_ui_session(self.api_base)
        seed_live_e2e_providers(self.api_base)
        if not wait_e2e_provider_ready(timeout_sec=90.0):
            pytest.fail(
                "Provider config not ready for the live Chrome E2E — run via ./myrm-dev test -m chrome_e2e after ./myrm-dev ready --chrome"
            )
        if self.approval:
            pin_private_hitl_mode(self.api_base)
        else:
            ensure_e2e_yolo_mode(api_url=self.api_base)
        self.agent_id = self._create_agent(label=label, system_prompt=system_prompt)
        self.ledger.register("agent", self.agent_id)
        agent_url = f"{self.ui_base}/?agentId={self.agent_id}"
        for attempt in range(_MAX_PAGE_ATTEMPTS):
            heartbeat_once()
            self.turn_sent = False
            try:
                with open_mcp_page(agent_url, timeout_ms=120_000) as (client, page):
                    chat = McpChatSession(client, page)
                    await chat.bootstrap(agent_url, timeout_sec=180.0)
                    await self._apply_bootstrap(chat)
                    await flow(chat)
                return
            except (AssertionError, RuntimeError, TimeoutError):
                if self.turn_sent or attempt == _MAX_PAGE_ATTEMPTS - 1:
                    raise
                await asyncio.sleep(2.0)

    async def open_chat(self, chat: McpChatSession) -> tuple[str, Path]:
        """Opens a fresh chat of the agent and seeds its workspace; returns the chat id and the seeded file, whose directory is the workspace."""
        await chat.dismiss_modals()
        await poll_until_ready(chat, AGENT_READY_JS, timeout_sec=90.0, what="E2E chat bridge after loading the agent")
        await chat.ensure_react_e2e_bridge(timeout_sec=60.0)
        await pin_lite_model_for_e2e(chat)
        self.trace("model_pinned")
        await chat.click_new_chat()
        await chat.ensure_chat_surface(BASE_URL)
        ensured = await evaluate(chat, ENSURE_CHAT_SESSION_JS, intent=EvaluateIntent.ROUTE_ATTACH)
        assert ensured.get("ok") is True, ensured
        # The new-chat reset reloads the page at "/", which drops the agent the page was opened with: the chat runs on the node's
        # agent, with its rules, only once the page holds the agent again.
        applied = await evaluate(chat, apply_agent_from_e2e_api_js(self.agent_id), intent=EvaluateIntent.AGENT_SUBMIT)
        assert applied.get("ok") is True, f"the chat page did not take the node's agent: {applied}"
        chat_id = str((await chat.bridge_chat_id()) or "").strip()
        assert chat_id, "Expected client chat id after new chat before seeding workspace"
        self.trace("chat_opened")
        seed_path = seed_workspace_file(self.api_base, chat_id)
        self.trace("workspace_seeded")
        return chat_id, seed_path

    async def send_first_turn(self, chat: McpChatSession, prompt: str, chat_id: str) -> str:
        """Sends the chat's first message and returns the chat id the page reports for it.

        ``send_message`` returns only once the server holds the message (the sealed send), so the turn is followed through its
        stored rows, not through what the page shows: a page that was reset after the send cannot fail the node here.
        """
        sent = await chat.send_message(prompt, prompt)
        self.turn_sent = True
        self.trace("message_sent")
        for key in ("started", "submit"):
            reported = sent.get(key)
            if isinstance(reported, dict) and reported.get("chatId"):
                chat_id = str(reported["chatId"]).strip()
                break
        assert_chat_on_agent(self.api_base, chat_id, self.agent_id)
        heartbeat_once()
        return chat_id

    async def reload_chat(self, chat: McpChatSession, chat_id: str) -> None:
        """Loads the chat's own route anew, as a user's reload does: the page then shows the chat's stored rows.

        Nodes call it once, after their turns are over: the stored rows are final by then, and a page that was reset while a turn
        ran cannot cost the node.
        """
        touch_progress("live_chat_reload")
        await chat.navigate_to_chat(chat_id, BASE_URL, timeout_sec=120.0)
        self.trace("chat_route_ready")
