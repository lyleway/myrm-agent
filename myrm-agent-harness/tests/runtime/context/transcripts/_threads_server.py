"""A stand-in for ``codex app-server`` that answers only the thread requests a session source makes.

Run as ``python _threads_server.py`` with ``THREADS_SCENARIO`` naming a JSON file; each request it receives is appended
to ``requests.jsonl`` next to it. What a real Codex answers is covered by ``test_codex_sessions_real``; this stands in
for what a real one cannot be made to do on demand (a cursor that never ends, a server that dies mid-request).

Scenario keys:
  threads       the threads, newest first; a thread is {"id", "preview", "name", "cwd", "createdAt", "updatedAt"}
  turns         the turns of each thread, by thread id, oldest first
  loop_cursor   ``thread/turns/list`` never says it has no next page
  exit_on       the method on which the server exits instead of answering
  server_version  the version ``initialize`` says the server is (default "99.0.0", newer than any the host refuses)
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path

SCENARIO_PATH = Path(os.environ["THREADS_SCENARIO"])
LOG = SCENARIO_PATH.with_name("requests.jsonl")
SCENARIO = json.loads(SCENARIO_PATH.read_text())
_INVALID_REQUEST = -32600
_UNKNOWN_METHOD = -32601


def send(message: Mapping[str, object]) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def refuse(request_id: object, code: int, message: str) -> None:
    send({"id": request_id, "error": {"code": code, "message": message}})


def window(items: list[dict[str, object]], params: Mapping[str, object]) -> tuple[list[dict[str, object]], str | None]:
    """The page of ``items`` that ``params`` ask for; the cursor is the index the next page starts at."""
    cursor = params.get("cursor")
    start = 0
    if cursor is not None:
        if not isinstance(cursor, str) or not cursor.isdigit():
            raise ValueError(f"invalid cursor: {cursor}")
        start = int(cursor)
    limit = int(params.get("limit") or 50)
    end = start + limit
    return items[start:end], str(end) if end < len(items) else None


def handle(message: Mapping[str, object]) -> None:
    method, request_id = message.get("method"), message.get("id")
    raw = message.get("params")
    params: Mapping[str, object] = raw if isinstance(raw, dict) else {}
    with LOG.open("a") as log:
        log.write(json.dumps({"method": method, "params": params}) + "\n")
    if method == SCENARIO.get("exit_on"):
        sys.exit(3)
    threads: list[dict[str, object]] = SCENARIO["threads"]
    match method:
        case "initialize":
            name = params["clientInfo"]["name"]  # type: ignore[index]
            version = SCENARIO.get("server_version", "99.0.0")
            send({"id": request_id, "result": {"userAgent": f"{name}/{version} (Linux; x86_64) fake ({name}; 1)"}})
        case "thread/list":
            wanted = params.get("cwd")
            folders = [wanted] if isinstance(wanted, str) else wanted
            kept = [thread for thread in threads if folders is None or thread.get("cwd") in folders]
            try:
                page, following = window(kept, params)
            except ValueError as exc:
                refuse(request_id, _INVALID_REQUEST, str(exc))
                return
            send({"id": request_id, "result": {"data": page, "nextCursor": following}})
        case "thread/read":
            found = next((thread for thread in threads if thread["id"] == params.get("threadId")), None)
            if found is None:
                refuse(request_id, _INVALID_REQUEST, f"thread not loaded: {params.get('threadId')}")
                return
            send({"id": request_id, "result": {"thread": found}})
        case "thread/turns/list":
            turns: list[dict[str, object]] = SCENARIO["turns"].get(str(params.get("threadId")), [])
            if SCENARIO.get("loop_cursor"):
                send(
                    {
                        "id": request_id,
                        "result": {"data": turns if "cursor" not in params else [], "nextCursor": "loop"},
                    }
                )
                return
            page, following = window(turns, params)
            send({"id": request_id, "result": {"data": page, "nextCursor": following}})
        case _ if request_id is not None:
            refuse(request_id, _UNKNOWN_METHOD, f"unknown method {method}")


def main() -> None:
    for line in sys.stdin:
        handle(json.loads(line))


if __name__ == "__main__":
    main()
