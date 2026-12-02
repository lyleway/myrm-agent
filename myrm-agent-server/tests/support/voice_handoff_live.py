"""One slow voice turn on a live backend and what it leaves behind: the handoff to the background, the task and its notice.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: the private backend's URL and JSON over HTTP)
- tests.support.spoken_audio (POS: real speech for the microphone-less listener)
- tests.support.voicebox_capture (POS: records what the bridge asks to be spoken)
- tests.support.hitl_live_e2e (POS: pins the saved approval mode of the private backend)

[OUTPUT]
- VoiceHandoffTurn: the frames the listener saw, what was spoken and what became of the task
- slow_voice_turn: speaks to an agent whose first step outlasts the supervisor until its worker has tried the command
- json_object, panel_status, wait_for_the_worker_to_stop, wait_for_the_notice: reads of the backend the scenarios share

[POS]
Used by tests/e2e/test_voice_handoff_approval_posture_live_e2e.py, which holds the scenarios and their assertions.

The user asks to remember something. The agent keeps reminders in a git repository: it first sleeps for a few seconds longer than
the supervisor waits (a shell command that needs no approval, which is what carries the turn past the supervisor's limit) and then
creates a git branch (a shell command that asks in ask mode and runs unattended in YOLO mode, so the branch tells whether the
command ran). A turn counts only once its worker has tried that command, by running it or by stopping to ask: a model that
declines the steps leaves the policy unexercised, and a second turn gets the chance. A worker that tried the command against the
policy fails the test at once.

Real: the backend process and its database, the voice session WebSocket in Agent Bridge mode, the local faster-whisper model on
real speech (a system voice), the model of ``.env.test``, the kanban dispatcher and worker, the shell tool and the permission
engine. Stand-ins: the text-to-speech engine (a local Voicebox-protocol server that records what the bridge asks to be spoken)
and the listener (this module reads the socket frames).
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import pytest
import websockets
from cdp_chat.support import ensure_e2e_onboarding_complete, fetch_chat_messages, put_config_value, wait_e2e_provider_ready
from websockets.asyncio.client import ClientConnection

from app.api.voice.agent_bridge.common import (
    _FALLBACK_EN,
    _FALLBACK_ZH,
    _HANDOFF_HINT_EN,
    _HANDOFF_HINT_ZH,
    _VOICE_SUPERVISOR_TIMEOUT_S,
    _WORKING_HINT_EN,
    _WORKING_HINT_ZH,
)
from app.core.channel_bridge.persistent_background import INHERIT_APPROVAL_POLICY_KEY
from app.database.models.chat import VOICE_BACKGROUND_TASK_NOTICE_KEY
from app.services.kanban.task_runner.outcomes import APPROVAL_NEEDED_BLOCK_REASON
from tests.support.chrome_mcp_e2e import get_e2e_api_url, http_json
from tests.support.e2e_provider_seed import seed_live_e2e_providers
from tests.support.e2e_runtime_guard import e2e_lease_heartbeat_loop
from tests.support.hitl_live_e2e import pin_private_hitl_mode
from tests.support.spoken_audio import (
    SPOKEN_WORDS,
    SPOKEN_WORDS_ZH,
    synthesize_speech,
    synthesize_speech_zh,
    whisper_base_model_cached,
)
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
# The first clause of each failure fallback, as the bridge's text-to-speech segmentation speaks it.
_FALLBACK_OPENINGS = (_FALLBACK_EN.split(".")[0], _FALLBACK_ZH.split("，")[0])


@dataclass(frozen=True, slots=True)
class VoiceHandoffTurn:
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


def json_object(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _json_list(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _wait_for_the_handoff_task(api: str, chat_id: str) -> dict[str, object]:
    """The kanban task the voice turn of ``chat_id`` was handed to, as soon as the handoff has created it."""
    deadline = time.monotonic() + _HANDOFF_WITHIN_SEC
    while time.monotonic() < deadline:
        for row in _json_list(json_object(http_json("GET", f"{api}/api/v1/background-tasks")).get("tasks")):
            listed = json_object(row)
            if listed.get("kind") == "agent" and listed.get("chat_id") == chat_id:
                return json_object(http_json("GET", f"{api}/api/v1/kanban/tasks/{listed['task_id']}"))
        time.sleep(2.0)
    raise AssertionError(f"the voice turn of chat {chat_id} was never handed to a background task")


def panel_status(api: str, task_id: str) -> object:
    """The status the background tasks panel is given for ``task_id``, or ``None`` when the list does not have it."""
    for row in _json_list(json_object(http_json("GET", f"{api}/api/v1/background-tasks")).get("tasks")):
        if json_object(row).get("task_id") == task_id:
            return json_object(row).get("status")
    return None


def wait_for_the_worker_to_stop(api: str, task_id: str) -> dict[str, object]:
    """The task once the worker's run has ended it: blocked, completed, failed or waiting for review."""
    deadline = time.monotonic() + _TASK_ENDS_WITHIN_SEC
    task: dict[str, object] = {}
    while time.monotonic() < deadline:
        task = json_object(http_json("GET", f"{api}/api/v1/kanban/tasks/{task_id}"))
        if task.get("status") in _TASK_ENDED:
            return task
        time.sleep(3.0)
    raise AssertionError(f"task {task_id} did not end within {_TASK_ENDS_WITHIN_SEC:.0f}s: {task}")


def wait_for_the_notice(api: str, chat_id: str, task_id: str, status: str) -> dict[str, object] | None:
    """The message the voice work notifier leaves in the source chat to tell that ``task_id`` is ``status``, once delivered."""
    deadline = time.monotonic() + _NOTICE_WITHIN_SEC
    while time.monotonic() < deadline:
        for message in fetch_chat_messages(chat_id, api_url=api):
            meta = json_object(message.get("metadata"))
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
            task = await asyncio.to_thread(wait_for_the_worker_to_stop, api, str(task["task_id"]))
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
    return frames, task


def _speak_to_the_agent(api: str, workdir: Path, wav: bytes, *, yolo: bool, chinese: bool) -> VoiceHandoffTurn:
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
                "sttLanguage": "zh" if chinese else "en",
                "ttsMode": "always",
                "ttsProvider": "voicebox",
                "ttsBaseUrl": capture.base_url,
            },
            api_url=api,
        )
        config = {"type": "config", "mode": "agent_bridge", "agent_id": agent_id, "chat_id": chat_id, "keyterms": []}
        frames, task = asyncio.run(_speak_and_follow(api, config, wav, chat_id))
        notice = wait_for_the_notice(api, chat_id, str(task["task_id"]), str(task.get("status")))
        spoken = list(capture.spoken)

    turn = VoiceHandoffTurn(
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
        f"E2E_VOICE_HANDOFF_TURN: yolo={yolo} chinese={chinese} branch_exists={turn.branch_exists} task={task} "
        f"spoken={spoken} frames={timeline}",
        flush=True,
    )
    # The speech was heard and the turn was moved to the background, which is where the rest of the contract starts.
    words = SPOKEN_WORDS_ZH if chinese else SPOKEN_WORDS
    assert all(word in turn.transcript.lower() for word in words), f"speech recognition lost the request: {turn.transcript!r}"
    assert turn.handoff is not None, f"the turn was never handed to the background: {turn.frames}"
    # Before the handoff the user hears, in their language, that the agent is working. The speech synthesizer skips a phrase that is
    # too short without a word, so a hint that cannot be synthesized is missing from what was spoken.
    working_hint = _WORKING_HINT_ZH if chinese else _WORKING_HINT_EN
    assert working_hint in turn.spoken, f"the user was never told the agent is working: {turn.spoken}"
    # The notice is said in the language of the session, once: moving the turn to the background is not a failure, so no apology
    # or error follows it.
    assert turn.handoff["text"] == (_HANDOFF_HINT_ZH if chinese else _HANDOFF_HINT_EN), f"wrong handoff hint: {turn.handoff}"
    assert turn.handoff["text"] in turn.spoken, f"the handoff hint was announced but not spoken: {turn.spoken}"
    assert turn.spoken.count(str(turn.handoff["text"])) == 1, f"the handoff was announced more than once: {turn.spoken}"
    assert not any(opening in line for line in turn.spoken for opening in _FALLBACK_OPENINGS), (
        f"the user heard an apology after the handoff: {turn.spoken}"
    )
    assert not any(frame.get("type") == "agent_error" for frame in turn.frames), f"the handoff ended in an error: {turn.frames}"
    assert json_object(task.get("metadata")).get(INHERIT_APPROVAL_POLICY_KEY) is True, (
        f"the task does not ask for the saved policy: {task}"
    )
    return turn


def slow_voice_turn(workdir: Path, *, yolo: bool, chinese: bool = False) -> VoiceHandoffTurn:
    """Prepare a private backend and speak to an agent whose first step is slow until its worker has tried the command."""
    wav = synthesize_speech_zh(workdir / "speech.wav") if chinese else synthesize_speech(workdir / "speech.wav")
    if wav is None or not whisper_base_model_cached():
        pytest.skip("needs a system speech synthesizer (`say`) and the cached faster-whisper base model")

    api = get_e2e_api_url()
    seed_live_e2e_providers(api)
    assert wait_e2e_provider_ready(api_url=api, timeout_sec=120.0, poll_interval_sec=2.0), "provider not ready"
    ensure_e2e_onboarding_complete(api_url=api)
    pin_private_hitl_mode(api)
    http_json("POST", f"{api}/api/v1/features/voice_interaction/toggle", {"enabled": True})

    for attempt in range(1, _ATTEMPTS + 1):
        turn = _speak_to_the_agent(api, workdir, wav, yolo=yolo, chinese=chinese)
        if turn.tried_the_command:
            return turn
        print(
            f"E2E_VOICE_HANDOFF_RETRY: attempt={attempt} the worker never tried the command: {turn.task.get('result')!r}",
            flush=True,
        )
    raise AssertionError(
        f"the worker never tried the command in {_ATTEMPTS} turns, so the approval policy was not exercised: {turn.task}"
    )
