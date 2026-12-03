"""A live model turn changes a workspace file; after a page reload the chat's undo button puts the file back.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: CDP page helpers)
- tests.support.chrome_revert_live_page (POS: the scripts run in the chat page)
- tests.support.chrome_revert_live_turn (POS: waits for the model turn to end)
- tests.support.e2e_lite_model_pin (POS: pins the lite model the turn runs on and checks the pin)
- tests.support.e2e_runtime_guard (POS: heartbeat, resource ledger)

[OUTPUT]
- RevertLiveScenario: the turn asked of the model, the file before and after it, and what the undo list and review diff must show
- run_revert_live_scenario(): agent, chat, real model turn, page reload, undo through the UI, file back to its state before the turn

[POS]
Shared by the nodes of tests/e2e/test_revert_files_live_agent_chrome_e2e.py; each node there is one scenario, the flow lives here.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
import uuid
from dataclasses import dataclass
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

from tests.support.chrome_mcp_e2e import get_e2e_ui_url, http_json, open_mcp_page  # noqa: E402
from tests.support.chrome_revert_live_page import (  # noqa: E402
    AGENT_READY_JS,
    CLICK_CONFIRM_JS,
    ENSURE_CHAT_SESSION_JS,
    HOOK_RESYNC_JS,
    HYDRATE_JS,
    SUCCESS_STATE_JS,
    UNDO_BUTTON_JS,
    evaluate,
    expand_diff_script,
    open_popover_script,
    poll_until_ready,
    probe_changes_script,
)
from tests.support.chrome_revert_live_turn import wait_turn_end  # noqa: E402
from tests.support.e2e_lite_model_pin import pin_lite_model_for_e2e  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger, heartbeat_once  # noqa: E402

try:
    from e2e_session_runtime.lifecycle import touch_wall_progress
except ImportError:  # pragma: no cover - lib on PYTHONPATH in e2e only

    def touch_wall_progress(*, current_node: str | None = None) -> None:
        del current_node


BASE_URL = os.getenv("E2E_UI_BASE", shared_ui_base()).rstrip("/")

_MAX_PAGE_ATTEMPTS = 2
# The badge counts files, not writes: a file written twice in the turn is one change.
_ONE_FILE_TITLE = re.compile(r"Undo 1 file change|撤销 1 个文件变更")


@dataclass(frozen=True)
class RevertLiveScenario:
    """One live node: what the model is asked to do and what the undo must restore."""

    name: str
    filename: str
    prompt: str
    agent_prompt: str
    done_token: str
    # The file's text before the turn; None when the turn creates the file.
    before: str | None
    # The file's text when the turn is over (the model's trailing newline does not count).
    after: str
    # File tool calls the turn must have made for the scenario to be the one the node names.
    file_tool_calls: int
    # Lines the expanded review diff must show; empty when the file has no diff (a created file).
    diff_lines: tuple[str, ...] = ()


def _touch_progress(node: str) -> None:
    try:
        touch_wall_progress(current_node=node)
        heartbeat_once()
    except Exception:  # pragma: no cover - infra jitter resilience
        pass


def _create_agent(api_url: str, scenario: RevertLiveScenario) -> str:
    created = http_json(
        "POST",
        f"{api_url}/api/v1/user-agents",
        {
            "name": f"RevertFiles LIVE {scenario.name} {uuid.uuid4().hex[:8]}",
            "description": "Chrome LIVE E2E for revert-files after page reload",
            "system_prompt": scenario.agent_prompt,
            "skill_ids": [],
            "mcp_ids": [],
            "enabled_builtin_tools": ["code_execute"],
            "security_overrides": {"yoloModeEnabled": True, "yolo_mode_enabled_at": time.time()},
        },
    )
    assert isinstance(created, dict)
    data = created.get("data")
    agent_id = data.get("id") if isinstance(data, dict) else created.get("id")
    assert isinstance(agent_id, str) and agent_id
    return agent_id


def _seed_workspace_file(api_url: str, chat_id: str) -> Path:
    """Writes batch_edit_e2e.txt into the chat's workspace; the scenario's file lives next to it."""
    seeded = http_json("POST", f"{api_url}/api/v1/chats/test/seed-file-edit-batch-workspace?chat_id={chat_id}")
    assert isinstance(seeded, dict)
    assert str(seeded.get("chat_id")) == chat_id
    seed_path = Path(str(seeded["file_path"]))
    assert seed_path.is_file(), seeded
    return seed_path


def _snapshot_files(workspace: Path) -> dict[str, list[str]]:
    """The snapshot files the workspace holds per session, for the failure message of a changes list that came back empty."""
    snapshots = workspace / ".myrm" / "snapshots"
    if not snapshots.is_dir():
        return {}
    return {
        session.name: sorted(entry.name for entry in session.iterdir())
        for session in sorted(snapshots.iterdir())
        if session.is_dir()
    }


def _text_of(file_path: Path) -> str:
    return file_path.read_text(encoding="utf-8") if file_path.exists() else "<missing>"


class _LiveRevertRun:
    """The steps of one node, sharing its scenario, service addresses and trace log."""

    def __init__(self, scenario: RevertLiveScenario, ledger: E2EResourceLedger) -> None:
        self.scenario = scenario
        self.ledger = ledger
        self.api_base = get_e2e_api_url()
        self.ui_base = get_e2e_ui_url()
        self.trace_log = Path(f"/tmp/revert_live_trace_{scenario.name}.log")
        self.turn_sent = False

    def trace(self, stage: str, detail: str = "") -> None:
        try:
            with self.trace_log.open("a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%H:%M:%S')} [{stage}] {detail}\n")
        except OSError:  # pragma: no cover - diagnostic only
            pass

    def assert_state_after_turn(self, file_path: Path, calls: int, reply: str) -> None:
        scenario = self.scenario
        assert _text_of(file_path).strip() == scenario.after.strip(), (
            f"turn ended but {scenario.filename} is not what the scenario expects: content={_text_of(file_path)!r} assistant={reply[:400]!r}"
        )
        assert calls >= scenario.file_tool_calls, (
            f"the model made {calls} file tool call(s), the scenario needs {scenario.file_tool_calls}: assistant={reply[:400]!r}"
        )

    def assert_state_before_turn(self, file_path: Path) -> None:
        if self.scenario.before is None:
            assert not file_path.exists(), f"created file must not exist pre-turn: {file_path}"
        else:
            assert _text_of(file_path) == self.scenario.before, (
                f"fixture file differs from the scenario's pre-turn text: {file_path}"
            )

    def assert_restored(self, file_path: Path) -> None:
        if self.scenario.before is None:
            assert not file_path.exists(), f"created file not removed by revert: {file_path} content={_text_of(file_path)!r}"
        else:
            assert _text_of(file_path) == self.scenario.before, (
                f"file not back to its pre-turn text after revert: {_text_of(file_path)!r}"
            )

    async def open_chat_and_send(self, chat: McpChatSession) -> tuple[str, Path]:
        """Opens a fresh chat of the agent, seeds its workspace and sends the turn; returns the chat id and the scenario's file path."""
        scenario = self.scenario
        await chat.dismiss_modals()
        await poll_until_ready(chat, AGENT_READY_JS, timeout_sec=90.0, what="E2E chat bridge after loading the agent")
        await chat.ensure_react_e2e_bridge(timeout_sec=60.0)
        await pin_lite_model_for_e2e(chat)
        self.trace("model_pinned")
        await chat.click_new_chat()
        await chat.ensure_chat_surface(BASE_URL)
        ensured = await evaluate(chat, ENSURE_CHAT_SESSION_JS, intent=EvaluateIntent.ROUTE_ATTACH)
        assert ensured.get("ok") is True, ensured
        chat_id = str((await chat.bridge_chat_id()) or "").strip()
        assert chat_id, "Expected client chat id after new chat before seeding workspace"

        file_path = _seed_workspace_file(self.api_base, chat_id).parent / scenario.filename
        self.assert_state_before_turn(file_path)

        sent = await chat.send_message(scenario.prompt, scenario.prompt)
        self.turn_sent = True
        for key in ("started", "submit"):
            reported = sent.get(key)
            if isinstance(reported, dict) and reported.get("chatId"):
                chat_id = str(reported["chatId"]).strip()
                break
        heartbeat_once()
        await chat.wait_stream_started(scenario.prompt, timeout_sec=120.0, chat_id_hint=chat_id)
        await chat.navigate_to_chat(chat_id, BASE_URL, timeout_sec=90.0)
        return chat_id, file_path

    async def reload_and_list_changes(self, chat: McpChatSession, chat_id: str, file_path: Path) -> None:
        """Reloads the page and asks the changes endpoint as the undo button does: it must list the file once, by its first change."""
        scenario = self.scenario
        # The undo button resolves the turn by requestMessageId, which only a reloaded page restores from the stored row.
        _touch_progress("revert_live_reload")
        await chat.navigate_to_chat(chat_id, BASE_URL, timeout_sec=120.0)
        await evaluate(chat, HOOK_RESYNC_JS, recv_timeout=10.0)
        hydrated = await poll_until_ready(chat, HYDRATE_JS, timeout_sec=60.0, what="hydrate with requestMessageId")
        assert hydrated.get("isRPrefix") is True, f"requestMessageId must be an r- prefixed request id after reload: {hydrated}"

        probe = await evaluate(chat, probe_changes_script(scenario.filename), intent=EvaluateIntent.AGENT_SUBMIT)
        self.trace("probed", json.dumps(probe, ensure_ascii=False)[:300])
        snapshots = json.dumps(_snapshot_files(file_path.parent))
        assert probe.get("ok") is True, (
            f"the changes endpoint listed no change of the file: probe={probe}; snapshot files={snapshots}"
        )
        items = probe.get("items")
        assert isinstance(items, list) and len(items) == 1, (
            f"a file written {scenario.file_tool_calls}x must be listed once: {probe}"
        )
        first = items[0]
        expected_operation = "create" if scenario.before is None else "modify"
        assert isinstance(first, dict) and first.get("operation") == expected_operation, (
            f"the list must name the first change: {probe}"
        )

    async def undo_through_the_ui(self, chat: McpChatSession, file_path: Path) -> None:
        scenario = self.scenario
        button = await evaluate(chat, UNDO_BUTTON_JS)
        self.trace("undo_button", json.dumps(button, ensure_ascii=False)[:200])
        assert button.get("ready") is True, button
        assert _ONE_FILE_TITLE.search(str(button.get("title"))), (
            f"the undo button must announce exactly one file change: {button}"
        )

        popover = await evaluate(chat, open_popover_script(scenario.filename), intent=EvaluateIntent.AGENT_SUBMIT)
        self.trace("popover", json.dumps(popover, ensure_ascii=False)[:200])
        assert popover.get("ready") is True, json.dumps(popover, ensure_ascii=False)
        assert popover.get("rows") == 1, f"the popover must list the file once: {popover}"

        if scenario.diff_lines:
            expanded = await evaluate(chat, expand_diff_script(scenario.diff_lines), intent=EvaluateIntent.AGENT_SUBMIT)
            self.trace("diff_expanded", json.dumps(expanded, ensure_ascii=False)[:300])
            assert expanded.get("ready") is True, f"the review diff must show the turn's whole change: {expanded}"

        confirmed = await evaluate(chat, CLICK_CONFIRM_JS, intent=EvaluateIntent.AGENT_SUBMIT)
        assert confirmed.get("clicked") is True, confirmed
        await poll_until_ready(chat, SUCCESS_STATE_JS, timeout_sec=30.0, what="undo success (app_resync_required)")
        self.assert_restored(file_path)
        self.trace("restore_ok")

    async def flow(self, chat: McpChatSession) -> None:
        scenario = self.scenario
        self.trace_log.unlink(missing_ok=True)
        self.trace("flow_start")
        chat_id, file_path = await self.open_chat_and_send(chat)
        turn = await wait_turn_end(
            chat,
            chat_id,
            api_url=self.api_base,
            done_token=scenario.done_token,
            file_tool_calls=scenario.file_tool_calls,
            trace=self.trace,
        )
        self.assert_state_after_turn(file_path, turn.file_tool_calls, turn.reply)
        self.trace("turn_done", f"calls={turn.file_tool_calls}")
        await self.reload_and_list_changes(chat, chat_id, file_path)
        await self.undo_through_the_ui(chat, file_path)
        self.ledger.register("chat", chat_id)

    async def run(self) -> None:
        agent_id = _create_agent(self.api_base, self.scenario)
        self.ledger.register("agent", agent_id)
        agent_url = f"{self.ui_base}/?agentId={agent_id}"
        for attempt in range(_MAX_PAGE_ATTEMPTS):
            heartbeat_once()
            self.turn_sent = False
            try:
                with open_mcp_page(agent_url, timeout_ms=120_000) as (client, page):
                    chat = McpChatSession(client, page)
                    await chat.bootstrap(agent_url, timeout_sec=180.0)
                    await self._apply_bootstrap(chat)
                    await self.flow(chat)
                return
            except (AssertionError, RuntimeError, TimeoutError):
                # Once the model turn has started a retry only spends the body budget again, and the cause is the model, not the page.
                if self.turn_sent or attempt == _MAX_PAGE_ATTEMPTS - 1:
                    raise
                await asyncio.sleep(2.0)

    @staticmethod
    async def _apply_bootstrap(chat: McpChatSession) -> None:
        bootstrap_js = e2e_runtime_bootstrap_apply_js()
        if not bootstrap_js:
            await chat.ensure_e2e_api_base_binding()
            return
        result = await evaluate(chat, bootstrap_js, intent=EvaluateIntent.AGENT_SUBMIT)
        if result.get("ok") is not True:
            raise RuntimeError(f"E2E runtime bootstrap failed: {result}")


async def run_revert_live_scenario(scenario: RevertLiveScenario, ledger: E2EResourceLedger) -> None:
    """Runs one live revert scenario end to end; fails the node when a step does not hold."""
    if not wait_e2e_provider_ready():
        pytest.fail(
            "Provider config not ready for live revert E2E — run via ./myrm-dev test -m chrome_e2e after ./myrm-dev ready --chrome"
        )
    ensure_e2e_yolo_mode(api_url=get_e2e_api_url())
    await _LiveRevertRun(scenario, ledger).run()
