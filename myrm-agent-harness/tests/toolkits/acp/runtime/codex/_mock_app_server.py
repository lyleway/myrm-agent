"""A scripted stand-in for ``codex app-server``: JSON-RPC over stdio, a scenario file saying what each turn does.

Run as ``python _mock_app_server.py`` with ``MOCK_APP_SERVER_SCENARIO`` naming the scenario (a JSON file); everything
it receives, and what it was started with, is appended to ``log.jsonl`` next to it. It stands in for what a real Codex
cannot be made to do on demand: die in the middle of a turn, stay silent, refuse a request, ignore an interrupt, send
the notifications of another turn. What a real Codex does is covered by the ``test_real_codex_*`` tests.

Scenario keys (all optional):
  processes      one scenario for each server process that is started, in order (the last repeats); the keys below
                 then go inside each of them
  handshake      "ok" (default) or "exit" (writes ``stderr`` and exits ``exit_code``)
  silent         methods the server never answers, e.g. ["initialize", "thread/start"]; it stays alive and answers the rest
  delays         seconds each method takes to be answered, e.g. {"initialize": 1.0}; nothing else is handled meanwhile
  spawn_child    true: the server starts a program that outlives it unless the whole process group is stopped, the way
                 a Codex that started an MCP server has; its pid is logged as ``{"child": pid}``
  server_version the version ``initialize`` says the server is (default "99.0.0", newer than any the host refuses)
  user_agent     the whole ``userAgent`` ``initialize`` answers with, instead of one built from ``server_version``
  login          "ok" (default) or "refuse" for ``account/login/start``
  config         the ``config`` that ``config/read`` answers with
  resume         "ok" (default): ``thread/resume`` loads the thread asked for; "unknown": it says it holds no such
                 thread; "fail": it fails for another reason
  turns          a list of turns, one per ``turn/start`` (the last one repeats); a turn is a list of steps:
    {"notify": {"method", "params"}}      send a notification
    {"ask": {"method", "params"}}         send a request of the server and log the answer
    {"complete": {"status", "error"}}     send ``turn/completed``
    {"exit": code, "stderr": text}        write ``stderr`` and exit
    {"wait_interrupt": true}              block until ``turn/interrupt`` arrives (it is answered)
    {"hang": true}                        stay alive and ignore everything, an interrupt included
    {"sleep": seconds}
    {"refuse": {"code", "message"}}       (first step only) answer ``turn/start`` with this error instead of a turn
The strings ``$thread`` and ``$turn`` inside a step are replaced by the ids of the running turn.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TypedDict

SCENARIO_PATH = Path(os.environ["MOCK_APP_SERVER_SCENARIO"])
LOG = SCENARIO_PATH.with_name("log.jsonl")


class Step(TypedDict, total=False):
    """One step of a turn; the keys are the step kinds listed in the module docstring."""

    notify: Mapping[str, object]
    ask: Mapping[str, object]
    complete: Mapping[str, object]
    exit: int
    stderr: str
    wait_interrupt: bool
    hang: bool
    sleep: float
    refuse: Mapping[str, object]


class Scenario(TypedDict, total=False):
    """The scenario file; the keys are the ones listed in the module docstring."""

    processes: list[Scenario]
    handshake: str
    stderr: str
    exit_code: int
    silent: list[str]
    delays: dict[str, float]
    spawn_child: bool
    server_version: str
    user_agent: str
    login: str
    config: Mapping[str, object]
    resume: str
    turns: list[list[Step]]


def pick_scenario() -> Scenario:
    scenario: Scenario = json.loads(SCENARIO_PATH.read_text())
    processes = scenario.get("processes")
    if not processes:
        return scenario
    started = sum('{"start"' in line for line in LOG.read_text().splitlines()) if LOG.exists() else 0
    return processes[min(started, len(processes) - 1)]


SCENARIO = pick_scenario()
SILENT = frozenset(SCENARIO.get("silent", []))
DELAYS = SCENARIO.get("delays", {})

incoming: queue.Queue[dict[str, object] | None] = queue.Queue()
state = {"threads": 0, "turns": 0, "asked": 1000}


def log(entry: Mapping[str, object]) -> None:
    with LOG.open("a") as handle:
        handle.write(json.dumps(entry) + "\n")


def send(message: Mapping[str, object]) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def read_stdin() -> None:
    for line in sys.stdin:
        incoming.put(json.loads(line))
    incoming.put(None)


def substitute(value: object, ids: Mapping[str, str]) -> object:
    if isinstance(value, str):
        return ids.get(value, value)
    if isinstance(value, list):
        return [substitute(item, ids) for item in value]
    if isinstance(value, dict):
        return substitute_fields(value, ids)
    return value


def substitute_fields(message: Mapping[str, object], ids: Mapping[str, str]) -> dict[str, object]:
    return {key: substitute(item, ids) for key, item in message.items()}


def take(accept: Callable[[dict[str, object]], bool]) -> dict[str, object]:
    """The next message that ``accept`` wants; an interrupt that arrives meanwhile is answered and remembered."""
    while True:
        message = incoming.get()
        if message is None:
            sys.exit(0)
        log({"in": message})
        if message.get("method") == "turn/interrupt":
            send({"id": message["id"], "result": {}})
            state["interrupted"] = True
            if accept(message):
                return message
            continue
        if accept(message):
            return message


def run_turn(steps: list[Step], ids: Mapping[str, str]) -> None:
    for step in steps:
        if "notify" in step:
            send(substitute_fields(step["notify"], ids))
        elif "ask" in step:
            state["asked"] += 1
            ask = substitute_fields(step["ask"], ids)
            send({"id": state["asked"], "method": ask["method"], "params": ask["params"]})
            answer = take(lambda m: m.get("id") == state["asked"] and "method" not in m)
            log({"answer": answer.get("result", answer.get("error"))})
        elif "complete" in step:
            complete = step["complete"]
            turn: dict[str, object] = {"id": ids["$turn"], "status": complete["status"], "items": []}
            if complete.get("error"):
                turn["error"] = complete["error"]
            send({"method": "turn/completed", "params": {"threadId": ids["$thread"], "turn": turn}})
        elif "exit" in step:
            sys.stderr.write(str(step.get("stderr", "")))
            sys.stderr.flush()
            sys.exit(step["exit"])
        elif "wait_interrupt" in step:
            if not state.get("interrupted"):
                take(lambda m: m.get("method") == "turn/interrupt")
            state["interrupted"] = False
        elif "hang" in step:
            while True:
                time.sleep(3600)
        elif "sleep" in step:
            time.sleep(step["sleep"])


def handle(message: dict[str, object]) -> None:
    method, params = message.get("method"), message.get("params")
    if method in SILENT:
        return
    time.sleep(DELAYS.get(str(method), 0))
    assert isinstance(params, dict) or params is None
    params = params or {}

    def reply(result: object) -> None:
        send({"id": message["id"], "result": result})

    match method:
        case "initialize":
            if SCENARIO.get("handshake") == "exit":
                sys.stderr.write(str(SCENARIO.get("stderr", "")))
                sys.stderr.flush()
                sys.exit(SCENARIO.get("exit_code", 1))
            client = params["clientInfo"]
            assert isinstance(client, dict)
            version = SCENARIO.get("server_version", "99.0.0")
            user_agent = SCENARIO.get(
                "user_agent",
                f"{client['name']}/{version} (Linux; x86_64) mock ({client['name']}; {client['version']})",
            )
            reply({"userAgent": user_agent, "codexHome": "/tmp", "platformFamily": "unix", "platformOs": "linux"})
        case "account/login/start":
            if SCENARIO.get("login") == "refuse":
                send({"id": message["id"], "error": {"code": -32600, "message": "The key is not valid"}})
            else:
                reply({"type": "apiKey"})
        case "config/read":
            reply({"config": SCENARIO.get("config", {}), "origins": {}})
        case "thread/start":
            state["threads"] += 1
            reply({"thread": {"id": f"thread-{state['threads']}"}})
        case "thread/resume":
            if SCENARIO.get("resume") == "unknown":
                send({"id": message["id"], "error": {"code": -32600, "message": "no rollout found for thread id"}})
            elif SCENARIO.get("resume") == "fail":
                send(
                    {
                        "id": message["id"],
                        "error": {"code": -32603, "message": "failed to resume thread: the rollout is corrupt"},
                    }
                )
            else:
                reply({"thread": {"id": params["threadId"]}})
        case "turn/start":
            turns: list[list[Step]] = SCENARIO.get("turns") or [[]]
            steps = turns[min(state["turns"], len(turns) - 1)]
            state["turns"] += 1
            if steps and "refuse" in steps[0]:
                send({"id": message["id"], "error": steps[0]["refuse"]})
                return
            ids = {"$thread": str(params["threadId"]), "$turn": f"turn-{state['turns']}"}
            reply({"turn": {"id": ids["$turn"], "status": "inProgress", "items": []}})
            run_turn(steps, ids)
        case "turn/interrupt":
            reply({})
        case _ if "id" in message:
            send({"id": message["id"], "error": {"code": -32601, "message": f"unknown method {method}"}})


def main() -> None:
    log({"start": {"argv": sys.argv[1:], "cwd": os.getcwd(), "env": dict(os.environ), "pid": os.getpid()}})
    if SCENARIO.get("spawn_child"):
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(600)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        log({"child": child.pid})
    threading.Thread(target=read_stdin, daemon=True).start()
    while True:
        message = incoming.get()
        if message is None:
            return
        log({"in": message})
        handle(message)


if __name__ == "__main__":
    main()
