"""A real file-system world for the path floor suites.

[INPUT]
- myrm_agent_harness.agent.security.path_floor::path_floor_refusal (POS: the verdict under test)
- myrm_agent_harness.agent.security.types::PathPolicy (POS: the zones the floor judges against)

[OUTPUT]
- World: a workspace, a forbidden zone with a secret, an outside directory and the policy that forbids the zone
- world: the fixture building one World per test

[POS]
The floor judges what the operating system would open, so its red-line tests run against real directories, links,
FIFOs and sockets, never against mocked paths.
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from myrm_agent_harness.agent.security.path_floor import path_floor_refusal
from myrm_agent_harness.agent.security.types import PathPolicy


@dataclass(frozen=True, slots=True)
class World:
    """Directories under one short root (a socket path must fit in ``sun_path``, which a pytest tmp path may not)."""

    root: Path
    workspace: Path
    zone: Path
    outside: Path
    policy: PathPolicy

    def refusal(self, params: dict[str, object], policy: PathPolicy | None = None) -> str | None:
        """The message the floor refuses a call with *params* by, judged in this workspace."""
        refusal = path_floor_refusal(params, policy or self.policy, str(self.workspace))
        return None if refusal is None else refusal.message

    def keyed(self, text: str) -> str | None:
        """The verdict on *text* under a path key."""
        return self.refusal({"path": text})

    def unkeyed(self, text: str) -> str | None:
        """The verdict on *text* under a key no tool is known to take a path under."""
        return self.refusal({"note": text})


@pytest.fixture
def world() -> Iterator[World]:
    root = Path(tempfile.mkdtemp(prefix="pf", dir="/tmp")).resolve()
    workspace, zone, outside = root / "ws", root / "zone", root / "out"
    for directory in (workspace, zone, outside):
        directory.mkdir()
    (zone / "secret.txt").write_text("secret")
    (workspace / "notes.txt").write_text("notes")
    forbidden = PathPolicy().forbidden_paths | {str(zone)}
    yield World(root, workspace, zone, outside, PathPolicy(forbidden_paths=frozenset(forbidden)))
    shutil.rmtree(root, ignore_errors=True)
