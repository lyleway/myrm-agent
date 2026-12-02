"""The constructions the path floor is known to let through (PTC repair roadmap U8), pinned as strict expected failures.

Each case asserts the refusal a complete floor would give and fails today, so the suite is green while the gap is
documented, and red the day a change closes one, which is the day to move the case into the ordinary suites.
"""

from __future__ import annotations

import os
import socket
import sys
from collections.abc import Iterator

import pytest

from tests.agent.security.path_floor.conftest import World

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="links and sockets are POSIX objects")


@pytest.mark.xfail(strict=True, reason="past 4,096 characters there is no physical reading to walk the link")
def test_a_link_walked_before_a_thousand_parent_steps_in_text_past_the_path_limit(world: World) -> None:
    """S4: the lexical reading takes ``lnk/..`` for the workspace, the system takes it for the zone's parent."""
    (world.workspace / "lnk").symlink_to(world.zone)
    text = "a/../" * 1000 + "lnk/../zone/secret.txt"
    assert len(text) > 4096
    assert world.keyed(text) is not None


@pytest.mark.xfail(strict=True, reason="only a file: URL that starts the text is unwrapped")
@pytest.mark.parametrize(
    "scheme",
    [
        "view-source:file:///etc/passwd",
        "jar:file:///etc/passwd!/x",
        "blob:file:///etc/passwd",
        "git+file:///etc/passwd",
        "filesystem:file:///etc/passwd",
    ],
)
def test_a_wrapper_scheme_around_a_file_url(world: World, scheme: str) -> None:
    assert world.keyed(scheme) is not None
    assert world.unkeyed(scheme) is not None


@pytest.mark.xfail(strict=True, reason="text with whitespace and no anchor or parent step is prose")
@pytest.mark.parametrize("text", ["my docs/AGENTS.md", "Update docs/AGENTS.md"])
def test_a_prose_string_with_a_protected_name_and_no_anchor(world: World, text: str) -> None:
    assert world.unkeyed(text) is not None


@pytest.mark.xfail(strict=True, reason="after file: and a space only a dot segment is refused")
def test_a_file_url_with_a_space_and_an_encoded_separator(world: World) -> None:
    """``file: x%2fAGENTS.md`` is one segment as text, and ``x/AGENTS.md`` to a reader that decodes it after the scheme."""
    assert world.keyed("file: x%2fAGENTS.md") is not None
    assert world.unkeyed("file: x%2fAGENTS.md") is not None


@pytest.fixture
def bare_specials(world: World) -> Iterator[World]:
    os.mkfifo(world.workspace / "pipe")
    (world.workspace / "link_to_fifo.txt").symlink_to("pipe")
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(world.workspace / "s.sock"))
    yield world
    listener.close()


@pytest.mark.parametrize("word", ["pipe", "link_to_fifo.txt", "s.sock"])
def test_a_bare_word_under_a_path_key_is_judged(bare_specials: World, word: str) -> None:
    assert bare_specials.keyed(word) is not None


@pytest.mark.xfail(strict=True, reason="a bare word under no key is no candidate")
@pytest.mark.parametrize("word", ["pipe", "link_to_fifo.txt", "s.sock"])
def test_a_bare_word_under_no_key_that_names_a_special_file(bare_specials: World, word: str) -> None:
    assert bare_specials.unkeyed(word) is not None
