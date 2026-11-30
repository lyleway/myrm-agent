"""Runs inside the fresh environment of ``fresh_install_smoke.py``; imports only the installed wheel and the stdlib.

[INPUT]
- argv: the phase (``extra-missing`` or ``stub-turn``), the path of the stub ACP agent and the path of the README
  whose delegation example the ``stub-turn`` phase runs

[OUTPUT]
- main(): exit 0 when the phase behaves as a user of the installed framework would see it; one line saying what
  differed otherwise

[POS]
The program a host of the framework would write to delegate turns to an agent, and the one the README shows it. Every
name either uses comes from the public surface ``myrm_agent_harness.api.delegation``, so a name a host needs and the
surface lacks ends this run, and so does a README example that no longer runs.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, cast

from myrm_agent_harness.api.delegation import (
    ClientIdentity,
    PermissionRequest,
    PermissionVerdict,
    RuntimeConfig,
    RuntimeEvent,
    RuntimeEventType,
    RuntimePool,
)

_EXTRA_HINT = "myrm-agent-harness[acp]"
_HOST = ClientIdentity(name="fresh-install-smoke", title="Fresh Install Smoke", version="9.9.9")
_ASK_MODE = "default"
# The smallest CLI a host can delegate to: one event line carrying the prompt it was given as its last argument.
_FAKE_CLI = (
    'import json, sys\nprint(json.dumps({"type": "assistant", "content": "[cli] " + sys.argv[-1]}), flush=True)\n'
)

_EXAMPLE_MARK = "<!-- fresh-install-smoke: runs this example -->"
_EXAMPLE = re.compile(re.escape(_EXAMPLE_MARK) + r"\s*```python\n(.*?)```", re.DOTALL)


class _Delegate(Protocol):
    """The ``delegate`` function the README example defines."""

    def __call__(
        self, command: str, args: list[str], prompt: str, workspace: str, ask_mode: str | None = None
    ) -> AsyncIterator[str]: ...


@dataclass(frozen=True, slots=True)
class _Setting:
    """What a check is given: the stub ACP agent, the README, and an empty workspace of its own."""

    stub_agent: Path
    readme: Path
    workspace: Path


type _Check = Callable[[_Setting], Awaitable[str | None]]


class _Broker:
    """A host's own permission policy: it records what the agent asks for and answers as it was told to."""

    def __init__(self, *, allow: bool) -> None:
        self.allow = allow
        self.requests: list[PermissionRequest] = []

    async def decide(self, request: PermissionRequest) -> PermissionVerdict:
        self.requests.append(request)
        return PermissionVerdict(allowed=self.allow)


async def _turn(
    config: RuntimeConfig, prompt: str, workspace: Path, broker: _Broker | None = None
) -> tuple[str, list[RuntimeEvent]]:
    """The text a turn streamed and its events; the pool is released whatever the turn did."""
    pool = RuntimePool(max_concurrent=1)
    pool.register("stub", config)
    try:
        turn = pool.run_turn(
            "stub", prompt, session_id="fresh-install-smoke", workspace=str(workspace), permissions=broker
        )
        events = [event async for event in turn]
    finally:
        await pool.close_all()
    text = "".join(str(event.data.get("content")) for event in events if event.type == RuntimeEventType.TEXT_DELTA)
    return text, events


def _acp(stub_agent: Path, *, ask_mode: str | None = _ASK_MODE) -> RuntimeConfig:
    """The stub agent is no agent the framework knows: a host runs it in ``safe`` by declaring the mode in which it asks."""
    return RuntimeConfig(
        backend_type="acp",
        command=sys.executable,
        args=[str(stub_agent), "--mode", _ASK_MODE],
        timeout_seconds=60,
        client=_HOST,
        ask_mode=ask_mode,
    )


def _ended(events: list[RuntimeEvent]) -> str | None:
    kinds = [event.type for event in events]
    return None if kinds[-1:] == [RuntimeEventType.DONE] else f"the turn did not end with done: {kinds}"


async def _acp_names_its_extra(setting: _Setting) -> str | None:
    _, events = await _turn(_acp(setting.stub_agent), "ping", setting.workspace)
    errors = [str(event.data.get("error")) for event in events if event.type == RuntimeEventType.ERROR]
    if not errors:
        return f"no error event without the acp extra: {[event.type for event in events]}"
    return None if _EXTRA_HINT in errors[0] else f"the error does not name {_EXTRA_HINT}: {errors[0]}"


async def _cli_turn_needs_no_extra(setting: _Setting) -> str | None:
    script = setting.workspace / "fake_cli.py"
    script.write_text(_FAKE_CLI, encoding="utf-8")
    config = RuntimeConfig(backend_type="cli", command=sys.executable, args=[str(script)], timeout_seconds=60)
    text, events = await _turn(config, "ping", setting.workspace)
    return _ended(events) or (None if text == "[cli] ping" else f"the CLI's answer did not stream: {text!r}")


async def _acp_answer_streams(setting: _Setting) -> str | None:
    text, events = await _turn(_acp(setting.stub_agent), "ping", setting.workspace)
    return _ended(events) or (None if "[echo] ping" in text else f"the stub agent's answer did not stream: {text!r}")


async def _agent_outside_the_contract_needs_an_ask_mode(setting: _Setting) -> str | None:
    _, events = await _turn(_acp(setting.stub_agent, ask_mode=None), "ping", setting.workspace)
    errors = [str(event.data.get("error")) for event in events if event.type == RuntimeEventType.ERROR]
    if not errors:
        return f"an agent that declares no ask_mode ran in safe: {[event.type for event in events]}"
    return None if "ask_mode" in errors[0] else f"the refusal does not name ask_mode: {errors[0]}"


async def _agent_is_told_who_the_host_is(setting: _Setting) -> str | None:
    text, _ = await _turn(_acp(setting.stub_agent), "/client", setting.workspace)
    told = json.loads(text.removeprefix("[client] ")) if text.startswith("[client] ") else text
    expected = {"name": _HOST.name, "title": _HOST.title, "version": _HOST.version}
    return None if told == expected else f"the agent was told {told!r}, not {expected!r}"


async def _hosts_verdict_decides_the_edit(setting: _Setting) -> str | None:
    problems: list[str] = []
    for allow in (True, False):
        broker = _Broker(allow=allow)
        target = setting.workspace / f"edit-{'allowed' if allow else 'denied'}.txt"
        prompt = "/edit " + json.dumps({"path": target.name, "content": "edited"})
        await _turn(_acp(setting.stub_agent), prompt, setting.workspace, broker)
        asked = {request.kind for request in broker.requests}
        if asked != {"edit"}:
            problems.append(f"the broker was asked about {sorted(map(str, asked))}, not an edit (allow={allow})")
        if target.exists() != allow:
            problems.append(
                f"the file {'is missing' if allow else 'was written'} after the host answered allow={allow}"
            )
    return "; ".join(problems) or None


def _readme_delegate(readme: Path) -> _Delegate:
    """The ``delegate`` function of the README's delegation example, executed as the README writes it."""
    example = _EXAMPLE.search(readme.read_text(encoding="utf-8"))
    if example is None:
        raise LookupError(f"{readme.name} has no example marked {_EXAMPLE_MARK!r}")
    # Not ``__main__``: the example's own entry point is for a reader, not for this run.
    namespace: dict[str, object] = {"__name__": "readme_example"}
    exec(compile(example.group(1), f"{readme.name} (delegation example)", "exec"), namespace)  # noqa: S102
    return cast("_Delegate", namespace["delegate"])


async def _joined(texts: AsyncIterator[str]) -> str:
    return "".join([text async for text in texts])


async def _readme_example_streams_and_keeps_its_policy(setting: _Setting) -> str | None:
    delegate = _readme_delegate(setting.readme)
    stub = [str(setting.stub_agent), "--mode", _ASK_MODE]
    workspace = str(setting.workspace)
    answer = await _joined(delegate(sys.executable, stub, "ping", workspace, ask_mode=_ASK_MODE))
    if "[echo] ping" not in answer:
        return f"the example's answer did not stream: {answer!r}"
    edit = "/edit " + json.dumps({"path": "edited.txt", "content": "x"})
    await _joined(delegate(sys.executable, stub, edit, workspace, ask_mode=_ASK_MODE))
    return "the example's read-only policy let an edit through" if (setting.workspace / "edited.txt").exists() else None


_PHASES: dict[str, tuple[_Check, ...]] = {
    "extra-missing": (_acp_names_its_extra, _cli_turn_needs_no_extra),
    "stub-turn": (
        _acp_answer_streams,
        _agent_outside_the_contract_needs_an_ask_mode,
        _agent_is_told_who_the_host_is,
        _hosts_verdict_decides_the_edit,
        _readme_example_streams_and_keeps_its_policy,
    ),
}


async def _first_problem(phase: str, stub_agent: Path, readme: Path) -> str | None:
    for check in _PHASES[phase]:
        with tempfile.TemporaryDirectory(prefix="myrm-smoke-workspace-") as workspace:
            problem = await check(_Setting(stub_agent, readme, Path(workspace).resolve()))
        if problem is not None:
            return f"{check.__name__.strip('_')}: {problem}"
    return None


def main(argv: list[str]) -> int:
    phase, stub_agent, readme = argv[0], Path(argv[1]), Path(argv[2])
    problem = asyncio.run(_first_problem(phase, stub_agent, readme))
    if problem is not None:
        print(problem)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
