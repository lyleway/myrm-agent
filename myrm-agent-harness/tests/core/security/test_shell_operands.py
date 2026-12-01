"""The operand reader hands a check the words a shell passes on to its programs, not the text that was typed.

Every case is a spelling that bash resolves differently from how it reads in the text: where a redirection ends, which
braces expand, what a quote keeps literal, which tilde is the home directory and which command goes there.
"""

from __future__ import annotations

import os
import random
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from myrm_agent_harness.core.security.shell_operands import (
    BRACE_EXPANSION_LIMIT,
    expand_braces,
    script_operands,
    split_heredocs,
)

posix_only = pytest.mark.skipif(os.name != "posix", reason="the reader follows bash's own quoting and home spellings")


class TestExpandBraces:
    @pytest.mark.parametrize(
        ("word", "expanded"),
        [
            ("plain", ("plain",)),
            ("{a,b}c", ("ac", "bc")),
            ("{a,b}{c,d}", ("ac", "ad", "bc", "bd")),
            ("{x,{y,z}}", ("x", "y", "z")),
            ("x{,}", ("x", "x")),
            ("{~,/tmp}/x", ("~/x", "/tmp/x")),
            ("{$HOME,/tmp}", ("$HOME", "/tmp")),
            # A sequence is read as its first member: digits and letters cannot make a ``/``, ``~`` or ``$``.
            ("{1..3}", ("1",)),
            ("{a..c}x", ("ax",)),
            ("{1..3..2}", ("1",)),
        ],
    )
    def test_a_word_becomes_the_words_bash_expands_it_to(self, word: str, expanded: tuple[str, ...]) -> None:
        assert expand_braces(word) == expanded

    @pytest.mark.parametrize("word", ["{}", "{a}", "${HOME}/x", "a{b", "a{b,c", "}{"])
    def test_a_brace_with_nothing_to_expand_is_text(self, word: str) -> None:
        assert expand_braces(word) == (word,)

    def test_a_word_of_exactly_the_limit_is_expanded(self) -> None:
        words = expand_braces("{,}" * 7 + "~/x")
        assert words is not None
        assert len(words) == BRACE_EXPANSION_LIMIT == 128
        assert set(words) == {"~/x"}

    def test_a_word_of_more_than_the_limit_is_refused(self) -> None:
        assert expand_braces("{,}" * 8 + "~/x") is None

    def test_a_word_of_more_opening_braces_than_any_real_word_has_is_refused_unread(self) -> None:
        assert expand_braces("{" * 65) is None


class TestSplitHeredocs:
    @pytest.mark.parametrize(
        ("script", "main", "bodies"),
        [
            ("cat <<EOF\nbody ~/x\nEOF\n", "cat <<EOF\n", ("body ~/x\n",)),
            ("cat <<-EOF\n\tbody\n\tEOF\n", "cat <<-EOF\n", ("\tbody\n",)),
            ("cat <<'EOF'\n$HOME\nEOF\nls", "cat <<'EOF'\nls", ("$HOME\n",)),
            ('cat <<"E O"\nbody\nE O\n', 'cat <<"E O"\n', ("body\n",)),
            ("cat << EOF > out\nbody\nEOF\n", "cat << EOF > out\n", ("body\n",)),
            ("cat <<A\na\nA\ncat <<B\nb\nB\n", "cat <<A\ncat <<B\n", ("a\n", "b\n")),
            # Each heredoc is closed by the first terminator after its own line, not by an earlier line or the last one.
            ("A\ncat <<A\nx\nA\n", "A\ncat <<A\n", ("x\n",)),
            ("cat <<A\na\nA\ncat <<A\nb\nA\n", "cat <<A\ncat <<A\n", ("a\n", "b\n")),
            ("cat <<A\nx\nA\nA\n", "cat <<A\nA\n", ("x\n",)),
            # Leading tabs close a ``<<-`` heredoc only.
            ("cat <<A\n\tA\nA\n", "cat <<A\n", ("\tA\n",)),
            ("cat <<-A\n\tx\n\t\tA\nlater", "cat <<-A\nlater", ("\tx\n",)),
            # The terminator may be the last line, with no line break after it.
            ("cat <<A\nx\nA", "cat <<A\n", ("x\n",)),
        ],
    )
    def test_the_body_of_a_heredoc_that_only_feeds_a_command_is_cut(
        self, script: str, main: str, bodies: tuple[str, ...]
    ) -> None:
        assert split_heredocs(script) == (main, bodies)

    def test_thousands_of_heredocs_that_never_close_are_read_in_linear_time(self) -> None:
        """Each unclosed heredoc used to read to the end of the script: 8,000 of them cost seconds of CPU."""
        script = "".join(f"cat <<A{number}\n" for number in range(8_000))

        started = time.process_time()
        assert split_heredocs(script) == (script, ())

        assert time.process_time() - started < 1.0

    @pytest.mark.parametrize(
        "script",
        [
            # A shell, ``eval`` or ``source`` runs the body, so it stays a part of the script.
            "bash <<EOF\ncat ~/x\nEOF\n",
            "sh <<EOF\nls\nEOF\n",
            "eval <<EOF\nrm x\nEOF\n",
            "source /dev/stdin <<EOF\nls\nEOF\n",
            # Not a heredoc: a here-string, an arithmetic shift, a quoted operator, a body that never ends.
            "cat <<<hello",
            "echo $((1<<2))\ncat x",
            "echo '<<EOF'\nbody\nEOF\n",
            "cat <<EOF\nnever closed",
            "cat <<(",
        ],
    )
    def test_text_that_may_run_or_is_no_heredoc_is_left_whole(self, script: str) -> None:
        assert split_heredocs(script) == (script, ())


@posix_only
class TestScriptOperands:
    @pytest.fixture(autouse=True)
    def home(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HOME", "/h")

    @pytest.mark.parametrize(
        ("script", "operands"),
        [
            ("cat<~/x", ["/h/x"]),
            ("cat>~/x", ["/h/x"]),
            ("echo hi>/tmp/x", ["hi", "/tmp/x"]),
            ("echo hi>>/tmp/x", ["hi", "/tmp/x"]),
            ("cat 2>/dev/null", ["2", "/dev/null"]),
        ],
    )
    def test_a_redirection_target_glued_to_its_operator_is_a_word(self, script: str, operands: list[str]) -> None:
        assert list(script_operands(script).words[1:]) == operands

    @pytest.mark.parametrize("script", ["echo '<div>'", 'echo "a > b"', "echo 'x>y'"])
    def test_a_quoted_angle_bracket_is_text_and_names_no_file(self, script: str) -> None:
        assert script_operands(script).words == ("echo",)

    @pytest.mark.parametrize(
        ("script", "operands"),
        [
            ("cat {~,/tmp}/x", ["/h/x", "/tmp/x"]),
            ("cat {a,b}{c,d}", ["ac", "ad", "bc", "bd"]),
            ("echo {,}", []),
            ("cat ''", []),
        ],
    )
    def test_braces_are_expanded_and_empty_words_dropped(self, script: str, operands: list[str]) -> None:
        reading = script_operands(script)
        assert list(reading.words[1:]) == operands
        assert reading.complete

    @pytest.mark.parametrize(
        ("script", "operand"),
        [
            ('echo "{a,b}"', "{a,b}"),
            ("echo '{a,b}'", "{a,b}"),
            (r"echo \{a,b\}", "{a,b}"),
            ("cat '~/x'", "~/x"),
            ('cat "~/x"', "~/x"),
            ("cat '$HOME/x'", "$HOME/x"),
            (r"cat \~/x", "~/x"),
            ("cat $HOMEDIR/x", "$HOMEDIR/x"),
            ("ls ~nosuchuser_zz/x", "~nosuchuser_zz/x"),
        ],
    )
    def test_a_quoted_or_escaped_character_stays_literal(self, script: str, operand: str) -> None:
        assert script_operands(script).words[1:] == (operand,)

    @pytest.mark.parametrize(
        ("script", "operand"),
        [
            ("cat ~/x", "/h/x"),
            ("cat ~", "/h"),
            ('cat "$HOME"/x', "/h/x"),
            ('cat "${HOME}/x"', "/h/x"),
            ("cat ${HOME}/x", "/h/x"),
            ("cat $HOME/x", "/h/x"),
            ("dd of=~/x", "of=/h/x"),
            ("export PATH=~/bin:~/lib:$PATH", "PATH=/h/bin:/h/lib:$PATH"),
        ],
    )
    def test_the_home_directory_is_expanded_where_bash_expands_it(self, script: str, operand: str) -> None:
        assert script_operands(script).words[1:] == (operand,)

    @pytest.mark.parametrize(
        ("script", "goes_home"),
        [
            ("cd", True),
            ("cd ~", True),
            ("cd -P", True),
            ("pushd", True),
            ("builtin cd", True),
            ("command cd", True),
            ("cd -", False),
            ("cd /tmp", False),
            ("cd -- /tmp", False),
            ("cd src", False),
            ("pushd /tmp", False),
        ],
    )
    def test_a_cd_without_a_directory_goes_home(self, script: str, goes_home: bool) -> None:
        assert ("/h" in script_operands(script).words) is goes_home

    def test_the_words_of_a_heredoc_that_only_feeds_a_command_are_data(self) -> None:
        reading = script_operands("cat <<EOF\n~/x\nEOF\n")
        assert "/h/x" not in reading.words
        assert reading.data_words == ("/h/x",)

    def test_the_data_bodies_are_left_unread_when_the_caller_does_not_ask_for_them(self) -> None:
        script = "cat <<EOF\n" + "{,}" * 8 + "~/x\nEOF\n"
        assert not script_operands(script).complete
        reading = script_operands(script, read_data=False)
        assert reading.data_words == ()
        assert reading.complete

    def test_the_words_of_a_heredoc_a_shell_runs_are_operands(self) -> None:
        reading = script_operands("bash <<EOF\ncat ~/x\nEOF\n")
        assert "/h/x" in reading.words
        assert reading.data_words == ()

    def test_a_word_with_too_many_results_is_left_as_typed_and_the_reading_is_incomplete(self) -> None:
        word = "{,}" * 8 + "~/x"
        reading = script_operands(f"cat {word}")
        assert reading.words == ("cat", word)
        assert not reading.complete

    def test_a_quoted_payload_with_many_braces_is_one_word_and_complete(self) -> None:
        payload = '{"a":' * 100 + '"~/x"' + "}" * 100
        reading = script_operands(f"curl -d '{payload}' https://example.com")
        assert reading.words[1:] == ("-d", payload, "https://example.com")
        assert reading.complete


# Spellings of one word: braces, quotes, escapes, tildes, ``$HOME``, and the ``=`` and ``:`` of an assignment.
_ALPHABET = ("a", "b", "x", "{", "}", ",", "'", '"', "\\", "/", "~", "$HOME", "${HOME}", "=", ":")
# ``$HOMEa`` and ``$HOME"a"`` name another variable, whose value the reader cannot know.
_HOME_THEN_NAME = re.compile(r"""\$HOME(?=[A-Za-z0-9_\\'"])""")


@posix_only
@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash to compare with")
class TestAgainstBash:
    def test_the_words_are_the_words_bash_passes_on(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HOME", "/h")
        rng = random.Random(710)
        compared = 0
        for _ in range(250):
            word = "".join(rng.choice(_ALPHABET) for _ in range(rng.randint(1, 9)))
            # ``~:`` is read as the home directory and a list entry here, which bash does not always do: stricter.
            if word.endswith("\\") or "~:" in word or _HOME_THEN_NAME.search(word):
                continue
            ran = subprocess.run(
                ["bash", "--noprofile", "--norc", "-c", f"printf '<%s>\\n' {word}"],
                cwd=tmp_path,
                env={"PATH": "/usr/bin:/bin", "HOME": "/h"},
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if ran.returncode != 0:
                continue
            passed_on = [line[1:-1] for line in ran.stdout.splitlines() if len(line) > 2]
            assert list(script_operands(f"echo {word}").words[1:]) == passed_on, f"words differ for {word!r}"
            compared += 1
        assert compared > 40  # the generator must produce enough valid words to mean something
