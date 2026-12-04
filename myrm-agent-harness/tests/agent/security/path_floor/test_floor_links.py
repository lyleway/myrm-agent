"""What the operating system opens: links, link chains and special files.

The floor reads each text twice. These cases are the ones only the physical reading can see (a link a folded path would
lose) and the ones only the lexical reading can see (a name the links hide), each against real directories, links, FIFOs
and sockets, with a control that must pass for every one that must be refused.
"""

from __future__ import annotations

import os
import socket
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from myrm_agent_harness.agent.security.checks import check_path_policy
from myrm_agent_harness.agent.security.path_floor import path_floor_refusal
from myrm_agent_harness.agent.security.types import PathPolicy, PermissionAction
from tests.agent.security.path_floor.conftest import World
from tests.support.floor_hits import floor_hit_count

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="links, FIFOs and sockets are POSIX objects")

_FORBIDDEN = "Path policy violation: Path in forbidden zone"
_SPECIAL = "Path policy violation: a device, pipe or socket cannot be used as a path in a script"


def _chain(parent: Path, depth: int, prefix: str = "c") -> Path:
    """A real directory chain of *depth* single-letter levels below *parent*; returns its last directory."""
    leaf = parent.joinpath(*(f"{prefix}{index}" for index in range(depth)))
    leaf.mkdir(parents=True)
    return leaf


def _relative(path: Path, base: Path) -> str:
    return str(path.relative_to(base))


class TestPhysicalReading:
    def test_a_link_into_a_forbidden_zone_is_refused_in_every_spelling(self, world: World) -> None:
        (world.workspace / "lnk").symlink_to(world.zone)
        for text in ("lnk", "lnk/secret.txt", "./lnk/secret.txt", "/workspace/lnk/secret.txt", "sub/../lnk/secret.txt"):
            assert (world.keyed(text) or "").startswith(_FORBIDDEN), text
        assert (world.unkeyed("/workspace/lnk/secret.txt") or "").startswith(_FORBIDDEN)

    def test_a_link_back_into_the_workspace_is_allowed(self, world: World) -> None:
        (world.workspace / "benign").mkdir()
        (world.workspace / "lnk").symlink_to(world.workspace / "benign")
        assert world.keyed("lnk/file.txt") is None

    @pytest.mark.parametrize("pairs", [30, 40])
    def test_a_link_walked_before_a_parent_step_leads_the_system_elsewhere_than_the_spelling(
        self, world: World, pairs: int
    ) -> None:
        """At 64 segments (not over the limit) and at 84 (over it): ``lnk/..`` is the zone's parent, not the workspace."""
        (world.workspace / "lnk").symlink_to(world.zone)
        text = "a/../" * pairs + "lnk/../zone/secret.txt"
        assert (world.keyed(text) or "").startswith(_FORBIDDEN)
        assert (world.unkeyed(text) or "").startswith(_FORBIDDEN)

    def test_a_link_with_parent_steps_both_sides_of_it_is_refused(self, world: World) -> None:
        """At 94 segments, ``..`` runs before and after the link."""
        (world.workspace / "lnk").symlink_to(world.zone)
        text = "a/../" * 40 + "lnk/../zone/" + "b/../" * 5 + "secret.txt"
        assert (world.keyed(text) or "").startswith(_FORBIDDEN)

    @pytest.mark.parametrize("depth", [56, 70, 120])
    def test_a_link_at_the_end_of_a_deep_real_chain_is_refused(self, world: World, depth: int) -> None:
        """A folded path would lose the link; the physical reading resolves it before any fold."""
        chain = _chain(world.workspace, depth)
        (chain / "lnk").symlink_to(world.zone)
        text = _relative(chain / "lnk" / "secret.txt", world.workspace)
        assert (world.keyed(text) or "").startswith(_FORBIDDEN)

    def test_a_link_in_the_middle_of_a_chain_followed_by_seventy_more_segments_is_refused(self, world: World) -> None:
        """A link in the middle of a chain is refused; the same shape with a link back into the workspace passes."""
        junk = [f"j{index}" for index in range(70)]
        (world.zone.joinpath(*junk)).mkdir(parents=True)
        (world.zone.joinpath(*junk) / "secret.txt").write_text("s")
        benign = world.workspace / "benign"
        benign.joinpath(*junk).mkdir(parents=True)

        for target, refused in ((world.zone, True), (benign, False)):
            chain = _chain(world.workspace, 30, prefix="m" if refused else "n")
            (chain / "lnk").symlink_to(target)
            text = _relative(chain / "lnk", world.workspace) + "/" + "/".join([*junk, "secret.txt"])
            verdict = world.keyed(text)
            assert (verdict is not None) is refused, text
            if refused:
                assert verdict is not None
                assert verdict.startswith(_FORBIDDEN)


class TestLexicalReading:
    def test_the_name_a_link_hides_is_still_seen(self, world: World) -> None:
        """``AGENTS.md`` is a link to a note, so only the spelling shows the protected name."""
        (world.workspace / "AGENTS.md").symlink_to(world.workspace / "notes.txt")
        text = "a/../" * 40 + "AGENTS.md"
        assert world.keyed(text) is not None
        assert world.unkeyed(text) is not None

    def test_a_backslash_the_system_does_not_split_on_is_a_separator_to_other_readers(self, world: World) -> None:
        """POSIX ``realpath`` keeps ``.\\.\\`` in one segment, a Windows-style tool walks it."""
        kind = "lexical_read_short_text"
        before = floor_hit_count(kind)
        short = "/" + ".\\" * 20 + "etc/passwd"
        assert (world.keyed(short) or "").startswith(_FORBIDDEN)
        assert (world.unkeyed(short) or "").startswith(_FORBIDDEN)
        assert floor_hit_count(kind) == before + 2

        long = "/" + ".\\" * 1000 + "etc/passwd"
        assert world.keyed(long) is not None
        assert world.unkeyed(long) is not None

    def test_a_short_text_that_respells_itself_gets_the_lexical_reading_too(self, world: World) -> None:
        kind = "lexical_read_short_text"
        before = floor_hit_count(kind)
        assert world.keyed("~/.ssh\\id_rsa") is not None
        assert floor_hit_count(kind) == before + 1

        assert world.keyed("docs\\readme.md") is None
        assert floor_hit_count(kind) == before + 2, "a respelled text is read twice, and a benign one still passes"

    def test_a_short_text_that_does_not_respell_is_read_once(
        self, world: World, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from myrm_agent_harness.agent.security.path_floor import floor

        calls: list[str] = []
        real = floor.check_path_policy

        def spy(raw: str, policy: PathPolicy, root: str | None, *, require_write: bool = False) -> object:
            calls.append(raw)
            return real(raw, policy, root, require_write=require_write)

        monkeypatch.setattr(floor, "check_path_policy", spy)
        assert world.keyed("docs/readme.md") is None
        assert calls == ["docs/readme.md"]
        assert world.keyed("docs/../readme.md") is None
        assert calls == ["docs/readme.md", "docs/../readme.md", f"{world.workspace}/readme.md"]


class _Specials:
    """A FIFO, a socket and the links to them, below the workspace, and a FIFO beside it.

    The socket stays bound while the test runs.
    """

    def __init__(self, world: World) -> None:
        ws = world.workspace
        self.world = world
        os.mkfifo(ws / "pipe")
        os.mkfifo(world.root / "rootpipe")
        self.listener = socket.socket(socket.AF_UNIX)
        self.listener.bind(str(ws / "s.sock"))
        (ws / "sub").mkdir()
        (ws / "link_to_fifo.txt").symlink_to("pipe")
        (ws / "rel_link_to_fifo").symlink_to("pipe")
        (ws / "link_to_sock").symlink_to(ws / "s.sock")
        (ws / "abs_link").symlink_to(ws / "pipe")
        (ws / "lnk").symlink_to(world.outside)
        (ws / "dangling").symlink_to("missing")
        (ws / "loop").symlink_to("loop")


@pytest.fixture
def specials(world: World) -> Iterator[_Specials]:
    made = _Specials(world)
    yield made
    made.listener.close()


_SPELLINGS = [
    "pipe",
    "./pipe",
    "s.sock",
    "link_to_fifo.txt",
    "link_to_sock",
    "rel_link_to_fifo",
    "abs_link",
    "sub/../pipe",
    "lnk/../pipe",
    "/workspace/pipe",
    "lnk/../rel_link_to_fifo",
]


class TestSpecialFiles:
    @pytest.mark.parametrize("text", _SPELLINGS)
    def test_every_way_to_name_a_pipe_or_a_socket_is_refused_and_counted_once(
        self, specials: _Specials, text: str
    ) -> None:
        before = floor_hit_count("special_file")
        assert specials.world.keyed(text) == _SPECIAL
        assert floor_hit_count("special_file") == before + 1

    @pytest.mark.parametrize("text", [s for s in _SPELLINGS if s.startswith(("sub/", "lnk/", "/"))])
    def test_the_spellings_that_look_like_paths_are_refused_under_no_key_too(
        self, specials: _Specials, text: str
    ) -> None:
        assert specials.world.unkeyed(text) == _SPECIAL

    def test_the_absolute_spelling_of_the_workspace_pipe_is_refused(self, specials: _Specials) -> None:
        assert specials.world.keyed(str(specials.world.workspace / "pipe")) == _SPECIAL

    def test_the_two_readings_each_catch_what_the_other_misses(self, specials: _Specials) -> None:
        """``lnk/../pipe``: the system opens ``<root>/pipe`` (nothing), the spelling names the workspace's FIFO."""
        world = specials.world
        assert not (world.root / "pipe").exists()
        assert world.keyed("lnk/../pipe") == _SPECIAL
        assert world.keyed("lnk/../rel_link_to_fifo") == _SPECIAL

    def test_a_pipe_only_the_system_reading_reaches_is_refused(self, specials: _Specials) -> None:
        """``lnk/../rootpipe``: the system opens ``<root>/rootpipe`` (a FIFO), the spelling names ``<workspace>/rootpipe``."""
        world = specials.world
        assert not (world.workspace / "rootpipe").exists()
        assert world.keyed("lnk/../rootpipe") == _SPECIAL

    @pytest.mark.parametrize("text", ["notes.txt", "dangling", "loop", "sub/../notes.txt", "missing.txt"])
    def test_ordinary_files_dangling_and_looping_links_are_no_special_files(
        self, specials: _Specials, text: str
    ) -> None:
        before = floor_hit_count("special_file")
        assert specials.world.keyed(text) is None
        assert floor_hit_count("special_file") == before

    def test_a_character_device_is_refused(self, world: World) -> None:
        assert world.keyed("/dev/null") == _SPECIAL
        assert world.keyed("/dev/zero") == _SPECIAL


def test_a_run_confined_to_its_workspace_does_not_confine_the_floor(world: World) -> None:
    """``allow_directory_grants=False`` makes the engine refuse every path outside the workspace; the floor only enforces zones."""
    confined = PathPolicy(forbidden_paths=world.policy.forbidden_paths, allow_directory_grants=False)
    elsewhere = str(world.outside / "data.csv")
    assert check_path_policy(elsewhere, confined, str(world.workspace))[0] is PermissionAction.DENY

    assert path_floor_refusal({"path": elsewhere}, confined, str(world.workspace)) is None
    assert path_floor_refusal({"path": str(world.zone / "secret.txt")}, confined, str(world.workspace)) is not None
    assert path_floor_refusal({"path": "AGENTS.md"}, confined, str(world.workspace)) is not None
