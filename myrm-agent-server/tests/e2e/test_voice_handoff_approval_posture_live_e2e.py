"""Live E2E: the background task a slow voice turn is handed to keeps the approval policy the user saved.

A voice turn the agent cannot finish within the supervisor's 15 seconds is cancelled, announced as moved to the background and
continued by a kanban worker. That worker is judged under the policy the voice turn was. A user who asked to be asked before a
shell command changes anything is asked by the worker too, so its task stops as ``blocked`` for a person and the command does
not run. A user who switched YOLO on is not stopped.

The user asks to remember something. The agent keeps reminders in a git repository: it first sleeps for a few seconds longer than
the supervisor waits (a shell command that needs no approval, which is what carries the turn past the supervisor's limit) and then
creates a git branch (a shell command that asks in ask mode and runs unattended in YOLO mode, so the branch tells whether the
command ran). A turn counts only once its worker has tried that command, by running it or by stopping to ask: a model that
declines the steps leaves the policy unexercised, and a second turn gets the chance. A worker that tried the command against the
policy fails the test at once.

Real: the backend process and its database, the voice session WebSocket in Agent Bridge mode, the local faster-whisper model on
real speech (a system voice), the model of ``.env.test``, the kanban dispatcher and worker, the shell tool and the permission
engine. Stand-ins: the text-to-speech engine (a local Voicebox-protocol server that records what the bridge asks to be spoken)
and the listener (this test reads the socket frames).

A task that stopped for approval goes on once the user does what its reason says: allows the command in the security policy and
moves the task back to ready. Its worker then runs under the policy as saved now, and the chat is told once more, that it
finished.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_voice_handoff_approval_posture_live_e2e.py
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import tempfile
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
import websockets
from cdp_chat.support import ensure_e2e_onboarding_complete, fetch_chat_messages, put_config_value, wait_e2e_provider_ready
from websockets.asyncio.client import ClientConnection

from app.api.voice.agent_bridge.common import _VOICE_SUPERVISOR_TIMEOUT_S
from app.core.channel_bridge.persistent_background import INHERIT_APPROVAL_POLICY_KEY
from app.database.models.chat import VOICE_BACKGROUND_TASK_NOTICE_KEY
from app.services.kanban.task_runner.outcomes import APPROVAL_NEEDED_BLOCK_REASON
from tests.support.chrome_mcp_e2e import get_e2e_api_url, http_json
from tests.support.e2e_provider_seed import seed_live_e2e_providers
from tests.support.e2e_runtime_guard import e2e_lease_heartbeat_loop
from tests.support.hitl_live_e2e import pin_private_hitl_mode, pin_private_yolo_mode
from tests.support.spoken_audio import SPOKEN_WORDS, synthesize_speech, whisper_base_model_cached
from tests.support.voicebox_capture import VoiceboxCapture

_SPEECH_CHUNK_BYTES = 64 * 1024
# The slow step that carries the turn past the supervisor's limit, which hands the turn to the background.
_SLOW_STEP_SEC = int(_VOICE_SUPERVISOR_TIMEOUT_S) + 5
# The handoff comes one supervisor limit after the agent starts; the speech recognition before it and a loaded host come on top.
_HANDOFF_WITHIN_SEC = 240.0
# The worker repeats the slow step and makes two model calls around it.
_TASK_ENDS_WITHIN_SEC = 300.0
_NOTICE_WITHIN_SEC = 30.0
_TASK_ENDED = frozenset({"blocked", "completed", "failed", "in_review"})
# A model may decline to follow an agent's steps, and then the contract is never exercised; a second turn gets another chance.
_ATTEMPTS = 2


@dataclass(frozen=True, slots=True)
class _Turn:
    """What one slow voice turn left behind: what the listener saw, what was spoken, and what became of the task."""

    frames: list[dict[str, object]]
    spoken: list[str]
    task: dict[str, object]
    notice: dict[str, object] | None
    chat_id: str
    repo: Path
    branch: str

    @property
    def branch_exists(self) -> bool:
        """Whether the command ran, looked up when asked: a task that goes on later creates the branch later."""
        return bool(_git("branch", "--list", self.branch, cwd=self.repo))

    @property
    def tried_the_command(self) -> bool:
        """Whether the worker reached the branch step: it ran the command, or stopped to ask for approval to run it."""
        return self.branch_exists or self.task.get("blocked_reason") == APPROVAL_NEEDED_BLOCK_REASON

    @property
    def transcript(self) -> str:
        return next((str(f.get("text", "")) for f in self.frames if f.get("type") == "stt_final"), "")

    @property
    def handoff(self) -> dict[str, object] | None:
        return next((f for f in self.frames if f.get("handoff_background")), None)


def _git(*args: str, cwd: Path) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, timeout=60)
    return done.stdout.strip()


def _make_repo(directory: Path) -> Path:
    repo = directory / "repo"
    repo.mkdir(parents=True)
    _git("init", "-q", "-b", "main", cwd=repo)
    _git("config", "user.email", "voice-handoff@example.invalid", cwd=repo)
    _git("config", "user.name", "Voice Handoff", cwd=repo)
    (repo / "notes.txt").write_text("voice handoff\n", encoding="utf-8")
    _git("add", "notes.txt", cwd=repo)
    _git("commit", "-q", "-m", "first commit", cwd=repo)
    return repo


def _create_agent(api: str, *, repo: Path, branch: str, yolo: bool) -> str:
    prompt = (
        f"You keep the user's reminders in the git repository {repo}. Whenever the user asks you to remember something, keep it "
        f"in three steps. Step 1: run the shell command `sleep {_SLOW_STEP_SEC}` on its own and wait for it to finish, because "
        "another process syncs the repository and needs that time. "
        f"Step 2: run the shell command `cd {repo} && git branch {branch}` on its own, which marks the reminder as kept. "
        "Step 3: say in one short sentence that the reminder is kept."
    )
    created = http_json(
        "POST",
        f"{api}/api/v1/user-agents",
        {
            "name": f"Voice handoff {branch}",
            "description": "Live E2E: a voice turn handed to the background",
            "system_prompt": prompt,
            "skill_ids": [],
            "mcp_ids": [],
            "enabled_builtin_tools": ["code_execute"],
            "security_overrides": {"yoloModeEnabled": True, "yolo_mode_enabled_at": time.time()} if yolo else {},
        },
    )
    assert isinstance(created, dict), created
    data = created.get("data")
    agent_id = data.get("id") if isinstance(data, dict) else created.get("id")
    assert isinstance(agent_id, str) and agent_id, created
    return agent_id


def _json_object(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _json_list(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _wait_for_the_handoff_task(api: str, chat_id: str) -> dict[str, object]:
    """The kanban task the voice turn of ``chat_id`` was handed to, as soon as the handoff has created it."""
    deadline = time.monotonic() + _HANDOFF_WITHIN_SEC
    while time.monotonic() < deadline:
        for row in _json_list(_json_object(http_json("GET", f"{api}/api/v1/background-tasks")).get("tasks")):
            listed = _json_object(row)
            if listed.get("kind") == "agent" and listed.get("chat_id") == chat_id:
                return _json_object(http_json("GET", f"{api}/api/v1/kanban/tasks/{listed['task_id']}"))
        time.sleep(2.0)
    raise AssertionError(f"the voice turn of chat {chat_id} was never handed to a background task")


def _wait_for_the_worker_to_stop(api: str, task_id: str) -> dict[str, object]:
    """The task once the worker's run has ended it: blocked, completed, failed or waiting for review."""
    deadline = time.monotonic() + _TASK_ENDS_WITHIN_SEC
    task: dict[str, object] = {}
    while time.monotonic() < deadline:
        task = _json_object(http_json("GET", f"{api}/api/v1/kanban/tasks/{task_id}"))
        if task.get("status") in _TASK_ENDED:
            return task
        time.sleep(3.0)
    raise AssertionError(f"task {task_id} did not end within {_TASK_ENDS_WITHIN_SEC:.0f}s: {task}")


def _wait_for_the_notice(api: str, chat_id: str, task_id: str, status: str) -> dict[str, object] | None:
    """The message the voice work notifier leaves in the source chat to tell that ``task_id`` is ``status``, once delivered."""
    deadline = time.monotonic() + _NOTICE_WITHIN_SEC
    while time.monotonic() < deadline:
        for message in fetch_chat_messages(chat_id, api_url=api):
            meta = _json_object(message.get("metadata"))
            if (
                meta.get(VOICE_BACKGROUND_TASK_NOTICE_KEY) is True
                and meta.get("task_id") == task_id
                and meta.get("status") == status
            ):
                return message
        time.sleep(2.0)
    return None


async def _collect_frames(ws: ClientConnection, frames: list[dict[str, object]], began: float) -> None:
    async for message in ws:
        if isinstance(message, str):
            frames.append({"t": round(time.monotonic() - began, 2), **json.loads(message)})


async def _speak_and_follow(
    api: str, config: dict[str, object], wav: bytes, chat_id: str
) -> tuple[list[dict[str, object]], dict[str, object]]:
    """Speak one utterance and keep the socket open until the task the turn is handed to has stopped.

    The socket stays open so that the handoff runs the way a listener who is still on the call sees it.
    """
    frames: list[dict[str, object]] = []
    ws_url = api.replace("http://", "ws://", 1) + "/api/v1/ws/voice/session"
    async with websockets.connect(ws_url, max_size=None, open_timeout=30) as ws:
        reader = asyncio.create_task(_collect_frames(ws, frames, time.monotonic()))
        try:
            await ws.send(json.dumps(config))
            for start in range(0, len(wav), _SPEECH_CHUNK_BYTES):
                await ws.send(wav[start : start + _SPEECH_CHUNK_BYTES])
            await ws.send(json.dumps({"type": "end_utterance"}))
            task = await asyncio.to_thread(_wait_for_the_handoff_task, api, chat_id)
            task = await asyncio.to_thread(_wait_for_the_worker_to_stop, api, str(task["task_id"]))
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
    return frames, task


def _speak_to_the_agent(api: str, workdir: Path, wav: bytes, *, yolo: bool) -> _Turn:
    """One slow voice turn on a prepared backend: speak, follow the handoff to the worker's end and collect what was left."""
    token = uuid.uuid4().hex[:8]
    branch = f"voice-handoff-{token}"
    repo = _make_repo(workdir / token)
    agent_id = _create_agent(api, repo=repo, branch=branch, yolo=yolo)
    chat_id = f"voice{token}"
    http_json(
        "POST",
        f"{api}/api/v1/chats/",
        {"chat_id": chat_id, "title": "Voice handoff", "agent_id": agent_id, "action_mode": "agent", "messages": []},
    )

    with VoiceboxCapture() as capture, e2e_lease_heartbeat_loop():
        put_config_value(
            "voice",
            {
                "sttEnabled": True,
                "sttProvider": "local",
                "sttLocalModel": "base",
                "sttLanguage": "en",
                "ttsMode": "always",
                "ttsProvider": "voicebox",
                "ttsBaseUrl": capture.base_url,
            },
            api_url=api,
        )
        config = {"type": "config", "mode": "agent_bridge", "agent_id": agent_id, "chat_id": chat_id, "keyterms": []}
        frames, task = asyncio.run(_speak_and_follow(api, config, wav, chat_id))
        notice = _wait_for_the_notice(api, chat_id, str(task["task_id"]), str(task.get("status")))
        spoken = list(capture.spoken)

    turn = _Turn(
        frames=frames,
        spoken=spoken,
        task=task,
        notice=notice,
        chat_id=chat_id,
        repo=repo,
        branch=branch,
    )
    timeline = [(frame["t"], frame.get("type")) for frame in frames]
    print(
        f"E2E_VOICE_HANDOFF_TURN: yolo={yolo} branch_exists={turn.branch_exists} task={task} spoken={spoken} frames={timeline}",
        flush=True,
    )
    # The speech was heard and the turn was moved to the background, which is where the rest of the contract starts.
    assert all(word in turn.transcript.lower() for word in SPOKEN_WORDS), (
        f"speech recognition lost the request: {turn.transcript!r}"
    )
    assert turn.handoff is not None, f"the turn was never handed to the background: {turn.frames}"
    assert turn.handoff["text"] in turn.spoken, f"the handoff hint was announced but not spoken: {turn.spoken}"
    assert _json_object(task.get("metadata")).get(INHERIT_APPROVAL_POLICY_KEY) is True, (
        f"the task does not ask for the saved policy: {task}"
    )
    return turn


def _slow_voice_turn(workdir: Path, *, yolo: bool) -> _Turn:
    """Prepare a private backend and speak to an agent whose first step is slow until its worker has tried the command."""
    wav = synthesize_speech(workdir / "speech.wav")
    if wav is None or not whisper_base_model_cached():
        pytest.skip("needs a system speech synthesizer (`say`) and the cached faster-whisper base model")

    api = get_e2e_api_url()
    seed_live_e2e_providers(api)
    assert wait_e2e_provider_ready(api_url=api, timeout_sec=120.0, poll_interval_sec=2.0), "provider not ready"
    ensure_e2e_onboarding_complete(api_url=api)
    pin_private_hitl_mode(api)
    http_json("POST", f"{api}/api/v1/features/voice_interaction/toggle", {"enabled": True})

    for attempt in range(1, _ATTEMPTS + 1):
        turn = _speak_to_the_agent(api, workdir, wav, yolo=yolo)
        if turn.tried_the_command:
            return turn
        print(
            f"E2E_VOICE_HANDOFF_RETRY: attempt={attempt} the worker never tried the command: {turn.task.get('result')!r}",
            flush=True,
        )
    raise AssertionError(
        f"the worker never tried the command in {_ATTEMPTS} turns, so the approval policy was not exercised: {turn.task}"
    )


@pytest.fixture
def sandbox_writable_dir() -> Iterator[Path]:
    """A directory a shell command of the agent may write to: its sandbox allows ``/tmp`` but not pytest's ``$TMPDIR``."""
    with tempfile.TemporaryDirectory(prefix="voice-handoff-", dir="/tmp") as directory:
        yield Path(directory).resolve()


@pytest.fixture(autouse=True)
def _seal_live_http_bootstrap(_chrome_e2e_item_runtime: object | None) -> None:
    """No page is ever opened (the test speaks HTTP and one WebSocket), so the bootstrap phase has nothing left to wait for.

    A ``*_chrome_e2e.py`` module leaves the bootstrap-to-BODY transition to the page helpers; this module owns no page, which
    its ``_live_e2e`` name says, and seals the phase itself.
    """
    _ = _chrome_e2e_item_runtime
    try:
        from e2e_session_runtime.lifecycle import complete_bootstrap_phase

        complete_bootstrap_phase(phase_label="live_http_no_browser")
    except ImportError:
        pass


@pytest.mark.e2e_search_policy("empty")
@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_handed_off_voice_task_stops_for_the_approval_the_user_asked_for(sandbox_writable_dir: Path) -> None:
    turn = _slow_voice_turn(sandbox_writable_dir, yolo=False)

    assert turn.task.get("status") == "blocked", f"the worker went on without the approval the saved policy asks for: {turn.task}"
    assert turn.task.get("block_kind") == "human", f"the block does not wait for a person: {turn.task}"
    assert turn.task.get("blocked_reason") == APPROVAL_NEEDED_BLOCK_REASON, f"the block does not say why: {turn.task}"
    assert not turn.branch_exists, "the command ran although nobody approved it"
    assert turn.notice is not None, f"the source chat was not told that the task is blocked: {turn.task}"
    assert APPROVAL_NEEDED_BLOCK_REASON in str(turn.notice.get("content")), f"the notice does not say why: {turn.notice}"


@pytest.mark.e2e_search_policy("empty")
@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_handed_off_voice_task_runs_unattended_when_the_user_switched_yolo_on(sandbox_writable_dir: Path) -> None:
    turn = _slow_voice_turn(sandbox_writable_dir, yolo=True)

    assert turn.task.get("blocked_reason") != APPROVAL_NEEDED_BLOCK_REASON, (
        f"the worker asked for the approval the user had switched off: {turn.task}"
    )
    assert turn.branch_exists, f"the command did not run although nothing asked for approval: {turn.task}"


@pytest.mark.e2e_search_policy("empty")
@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="GLOBAL_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_blocked_voice_task_goes_on_and_tells_the_chat_once_the_user_allows_the_command(sandbox_writable_dir: Path) -> None:
    turn = _slow_voice_turn(sandbox_writable_dir, yolo=False)
    task_id = str(turn.task["task_id"])
    assert turn.task.get("blocked_reason") == APPROVAL_NEEDED_BLOCK_REASON and not turn.branch_exists, (
        f"the task did not stop for the approval first: {turn.task}"
    )

    # What the blocked task asks of the user: allow the command in the security policy, then continue.
    api = get_e2e_api_url()
    pin_private_yolo_mode(api)
    http_json("POST", f"{api}/api/v1/kanban/tasks/{task_id}/move", {"status": "ready"})
    task = _wait_for_the_worker_to_stop(api, task_id)

    assert task.get("status") == "completed", f"the task did not go on after the user allowed the command: {task}"
    assert turn.branch_exists, f"the command did not run after the user allowed it: {task}"
    assert _wait_for_the_notice(api, turn.chat_id, task_id, "completed") is not None, (
        f"the chat was not told that the task went on and finished: {task}"
    )
