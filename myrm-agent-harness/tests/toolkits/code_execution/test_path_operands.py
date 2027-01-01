"""The paths a bash command names, as the path whitelist and the read-only classifier read them.

The whitelist judges where a word lands, not how it was typed, so every word the shell hands to its programs is a
candidate location: quotes resolved, home directory and braces expanded, scripts handed to a shell read too. Beside
them come the path-shaped words of the text as written. A relative candidate is placed under the workspace by the
validator, so a name that reaches outside through a symlink is refused as an absolute one is.
"""

from __future__ import annotations

import os

import pytest

from myrm_agent_harness.core.security.shell_wrapper_peel import MAX_COMMAND_READINGS
from myrm_agent_harness.toolkits.code_execution.security.path_operands import (
    extract_path_words,
    names_unresolvable_path,
    path_operands,
)

posix_only = pytest.mark.skipif(os.name != "posix", reason="home spellings and quoting follow bash")


class TestExtractPathWords:
    @pytest.mark.parametrize(
        ("command", "words"),
        [
            ("cat /etc/hostname", ["/etc/hostname"]),
            ("cat ~/notes.txt", ["~/notes.txt"]),
            ("cat $HOME/x", ["$HOME/x"]),
            ("cat ../../secret.txt", ["../../secret.txt"]),
            ("rm -rf ./foo/../../../etc/passwd", ["./foo/../../../etc/passwd"]),
            ("cat subdir/../../secret.txt", ["subdir/../../secret.txt"]),
            ("echo /valid/path /another", ["/valid/path", "/another"]),
            ("cat  /a   /b", ["/a", "/b"]),
            ("echo hello", []),
        ],
    )
    def test_the_path_shaped_words_of_the_text_as_written(self, command: str, words: list[str]) -> None:
        assert extract_path_words(command) == words


@posix_only
class TestPathOperands:
    @pytest.fixture(autouse=True)
    def home(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HOME", "/h")

    @pytest.mark.parametrize(
        ("command", "paths"),
        [
            # Where a word lands, whatever its spelling.
            ("cat<~/x", ("cat", "/h/x")),
            ("cat {~,/tmp}/x", ("cat", "/h/x", "/tmp/x")),
            ("cat '/tmp/x'", ("cat", "/tmp/x")),
            ('cat "$HOME"/x', ("cat", "/h/x")),
            ("cat x{,}", ("cat", "x")),
            ("cd", ("cd", "/h")),
            ("cd src && ls ..", ("..", "cd", "src", "ls")),
            ("cat src/../../x", ("src/../../x", "cat")),
            # The value of ``option=path`` is a candidate of its own; a list of directories stays one word.
            ("dd of=/x if=/y", ("dd", "of=/x", "/x", "if=/y", "/y")),
            ("cat --file=/etc/x", ("cat", "--file=/etc/x", "/etc/x")),
            ("PATH=/a:/b ls", ("PATH=/a:/b", "ls")),
            # A script handed to a shell is read with the line itself.
            ("bash -c 'cat ~/x'", ("~/x", "bash", "-c", "cat ~/x", "cat", "/h/x")),
            ("eval cat ~/x", ("~/x", "eval", "cat", "/h/x")),
            ("bash <<EOF\ncat ~/x\nEOF\n", ("~/x", "bash", "EOF", "cat", "/h/x")),
            # Text a command only reads names no file of its own, but is found as written, as it always was.
            ("cat <<EOF\n~/x\nEOF\n", ("~/x", "cat", "EOF")),
            ("echo 'a ~/x b'", ("~/x", "echo", "a ~/x b")),
            ("echo hello", ("echo", "hello")),
        ],
    )
    def test_the_candidate_locations_a_command_names(self, command: str, paths: tuple[str, ...]) -> None:
        operands = path_operands(command)
        assert operands.paths == paths
        assert operands.complete

    def test_a_location_named_twice_is_listed_once_in_order_of_appearance(self) -> None:
        assert path_operands("cat /a ~/x /a ~/x").paths == ("/a", "~/x", "cat", "/h/x")

    def test_a_word_with_too_many_brace_results_makes_the_reading_incomplete(self) -> None:
        assert not path_operands("cat " + "{,}" * 8 + "~/x").complete

    def test_text_a_command_only_reads_is_not_expanded_so_it_never_makes_the_reading_incomplete(self) -> None:
        assert path_operands("cat <<EOF\n" + "{,}" * 8 + "x\nEOF\n").complete

    def test_a_command_that_runs_too_many_scripts_is_incomplete(self) -> None:
        command = "; ".join(f"bash -c 'echo {n}'" for n in range(MAX_COMMAND_READINGS + 1))
        assert not path_operands(command).complete


class TestNamesUnresolvablePath:
    @pytest.mark.parametrize(
        "words",
        [
            ["$d/credentials"],
            ["${d}/x"],
            ["$OLDPWD/x"],
            ["$(whoami)/x"],
            ["`whoami`/x"],
            ["--file=$d/x"],
            ["of=$(whoami)/x"],
            ["$HOMEX/x"],
            ["-n", "5", "$d/x"],
        ],
    )
    def test_a_path_that_starts_with_a_variable_or_substitution_cannot_be_placed(self, words: list[str]) -> None:
        assert names_unresolvable_path(words)

    @pytest.mark.parametrize(
        "words",
        [
            ["$HOME/x"],
            ["${HOME}/x"],
            ["--file=$HOME/x"],
            ["$PWD/x"],
            ["${PWD}/x"],
            ["$(pwd)/x"],
            ["`pwd`/x"],
            ["of=$(pwd)/x"],
            ["src/$name"],
            ["cost: $price/unit"],
            ["$d"],
            ["x=$d"],
            ["/etc/passwd"],
            ["-n", "5"],
            [],
        ],
    )
    def test_a_known_place_a_variable_inside_a_path_or_a_bare_word_is_not_flagged(self, words: list[str]) -> None:
        assert not names_unresolvable_path(words)
