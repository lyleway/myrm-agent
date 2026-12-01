"""Which command lines start inline Python, read from the words a shell passes on rather than from the text.

``python -c`` is refused unless it is the whole command, so the reader has to find a run wherever a shell starts one
and nowhere else. A run counts behind a prefix, an interpreter path, a version or interpreter options, and in every
command line the line hands to a shell. Words that only name ``python -c`` run nothing: a quoted sentence, a comment,
the body of a heredoc a command only reads, a module or a script that merely has ``-c`` among its own arguments.
"""

from __future__ import annotations

import time

import pytest

from myrm_agent_harness.toolkits.code_execution.security.inline_python import find_inline_python
from myrm_agent_harness.toolkits.code_execution.security.shell_command_analyzer import CommandThreat, analyze_command
from myrm_agent_harness.toolkits.code_execution.security.shell_command_readings import command_readings


def _found(command: str) -> str | None:
    """What the analyzer asks: the inline Python among the command lines the line is read as."""
    return find_inline_python(command_readings(command).lines)


def _refusal(command: str) -> CommandThreat | None:
    """The refusal of an inline Python run among the threats the analyzer finds in *command*, if it has one."""
    return next((t for t in analyze_command(command) if t.detail.startswith("Python inline execution")), None)


# (command, the words that start the run).
RUNS: list[tuple[str, str]] = [
    ("python -c 'print(1)'", "python -c"),
    ("python3 -c 'print(1)'", "python3 -c"),
    ("echo go && python3 -c 'print(1)'", "python3 -c"),
    ("python3 -c 'print(1)' | head", "python3 -c"),
    ("python3 -u -c 'print(1)'", "python3 -u -c"),
    ("python3 -W ignore -c 'print(1)'", "python3 -W ignore -c"),
    ("python3 -Wignore -c 'print(1)'", "python3 -Wignore -c"),
    ("python3 -X dev -c 'print(1)'", "python3 -X dev -c"),
    ("python3 -I -E -s -c 'print(1)'", "python3 -I -E -s -c"),
    ("python3 -OO -c 'print(1)'", "python3 -OO -c"),
    ("python3 -uc 'print(1)'", "python3 -uc"),
    ("python3 -c'print(1)'", "python3 -c"),
    ("python3 --check-hash-based-pycs never -c 'print(1)'", "python3 --check-hash-based-pycs never -c"),
    ("python3 -W error -X dev -u -c 'print(1)'", "python3 -W error -X dev -u -c"),
    ("python2 -c 'print(1)'", "python2 -c"),
    ("python3.12 -c 'print(1)'", "python3.12 -c"),
    ("python3.13t -c 'print(1)'", "python3.13t -c"),
    ("PYTHON3 -c 'print(1)'", "PYTHON3 -c"),
    ("$PYTHON -c 'print(1)'", "$PYTHON -c"),
    ("${PYTHON} -u -c 'print(1)'", "${PYTHON} -u -c"),
    ('"$PYTHON3" -c "print(1)"', "$PYTHON3 -c"),
    ("PYTHON=python3; $PYTHON -c 'print(1)'", "$PYTHON -c"),
    ("/usr/bin/python3 -c 'print(1)'", "/usr/bin/python3 -c"),
    ("./.venv/bin/python -u -c 'print(1)'", "./.venv/bin/python -u -c"),
    ('"python3" -c "print(1)"', "python3 -c"),
    ('pyth"on3" "-c" "print(1)"', "python3 -c"),
    ("\\python3 -c 'print(1)'", "python3 -c"),
    ("PYTHONPATH=. python3 -c 'print(1)'", "python3 -c"),
    ("sudo -u me env A=1 python3.12 -u -c 'print(1)'", "python3.12 -u -c"),
    ("timeout 5 python3 -c 'print(1)'", "python3 -c"),
    ("uv run python -c 'print(1)'", "python -c"),
    ("docker exec ctr python3 -c 'print(1)'", "python3 -c"),
    ("ssh host python3 -c 'print(1)'", "python3 -c"),
    ("find . -name '*.py' -exec python3 -c 'print(1)' {} \\;", "python3 -c"),
    ("if true; then python3 -u -c 'print(1)'; fi", "python3 -u -c"),
    ("for f in a b; do python3 -c 'print(1)'; done", "python3 -c"),
    ("(python3 -c 'print(1)')", "python3 -c"),
    ("if true; then (python3 -c 'print(1)'); fi", "python3 -c"),
    ("{ (python3 -u -c 'print(1)'); }", "python3 -u -c"),
    ("time (python3 -c 'print(1)')", "python3 -c"),
    ("while (python3 -c 'print(1)'); do :; done", "python3 -c"),
    ("case x in x) (python3 -c 'print(1)');; esac", "python3 -c"),
    ("{ python3 -c 'print(1)'; }", "python3 -c"),
    ("diff <(python3 -c 'print(1)') expected.txt", "python3 -c"),
    ("python3 -c", "python3 -c"),
    # Command lines the line hands to a shell.
    ("bash -c \"python3 -u -c 'print(1)'\"", "python3 -u -c"),
    ("eval 'python3 -c x'", "python3 -c"),
    ("echo \"$(python3 -c 'print(1)')\"", "python3 -c"),
    ("echo `python3 -W ignore -c 'print(1)'`", "python3 -W ignore -c"),
    ("docker exec ctr sh -c 'cd app && python3.12 -c x'", "python3.12 -c"),
    # A substitution whose body holds a separator or quotes of its own is read whole.
    ("x=$(python3 -c 'print(1)' | tr a b)", "python3 -c"),
    ("x=$(python3 -c 'print(1)'; echo y)", "python3 -c"),
    ('echo "$(python3 -c "import os; print(os.getcwd())")"', "python3 -c"),
    ('echo "result: $(python3 -c "import os; print(os.getcwd())") done"', "python3 -c"),
    ('echo "$(cd d && python3 -u -c "print(1)")"', "python3 -u -c"),
    ('echo "$(echo "$(python3 -c "print(1)")")"', "python3 -c"),
    ("echo $(echo $(python3 -c 'print(1)'))", "python3 -c"),
    ("echo ${x:-$(python3 -c 'print(1)')}", "python3 -c"),
    ("echo $(( $(python3 -c 'print(1)') + 1 ))", "python3 -c"),
    ("for i in 1 2; do\n  x=$(python3 -c 'print(1)' | tr a b)\ndone", "python3 -c"),
    # A heredoc a command only reads still expands a substitution in its body.
    ("cat <<EOF\nresult: $(python3 -c 'print(1)')\nEOF", "python3 -c"),
    # A heredoc body is a script when a shell reads it.
    ("bash <<EOF\npython3 -c 'print(1)'\nEOF", "python3 -c"),
    ("cat <<EOF | sh\npython3 -u -c 'print(1)'\nEOF", "python3 -u -c"),
    ("echo a\n  python3 -c 'print(1)'\necho b", "python3 -c"),
]

# Text that names ``python -c`` or runs the interpreter some other way.
NOT_RUNS: list[tuple[str, str]] = [
    ("echo 'python3 -c'", "single-quoted sentence"),
    ('echo "use python3 -c here"', "double-quoted sentence"),
    ('git commit -m "docs: stop wrapping python3 -c in bash"', "commit message"),
    ('grep "python3 -c " README.md', "grep pattern"),
    ('grep -rn "python3 -c" docs/', "grep pattern over a tree"),
    ('gh pr create --body "the rule refused python -c"', "pull request body"),
    ("ls # python3 -c x", "comment"),
    ("cat > note.md <<EOF\nnever python3 -c here\nEOF", "heredoc written to a file"),
    ("cat <<'EOF'\npython3 -c 'print(1)'\nEOF", "heredoc shown by cat"),
    ("cat > run.sh <<'EOF'\npython3 -u -c 'print(1)'\nEOF\nchmod +x run.sh", "heredoc writing a script file"),
    ("python3 - <<'PY'\nprint('python3 -c')\nPY\necho done", "stdin program that prints the words"),
    ("tee notes.txt <<EOF\npython3 -c\nEOF", "heredoc written by tee"),
    ("echo '$(python3 -c x)'", "substitution in single quotes"),
    ('echo "\\$(python3 -c x)"', "escaped substitution"),
    ("echo $((python3 -c x))", "arithmetic expansion"),
    ('echo "$(echo "python3 -c x")"', "words quoted inside a substitution"),
    ("python3 -m pytest -c pytest.ini", "module with its own -c"),
    ("python3 -mpytest -c pytest.ini", "module glued to -m"),
    ("python3 -W error -m pytest -c pytest.ini", "module after an option with a value"),
    ("python3 script.py -c conf", "script with its own -c"),
    ("python3 -u script.py -c conf", "script after an option"),
    ("python3 - -c", "program from standard input"),
    ("python3 -- -c x", "-c named after the end of the options"),
    ("python3 -V", "version"),
    ("python3 --version", "long option"),
    ("python3 -X dev script.py", "script after an option with a value"),
    ("python3 -W python3 script.py -c x", "interpreter name as an option value"),
    ("pip install python-dotenv -c constraints.txt", "package named python-something"),
    ("python\u0663 -c 'print(1)'", "a digit that is no version number"),
    ("echo $PYTHONPATH -c x", "variable that only starts with the interpreter's name"),
    ("PYTHONPATH=. pytest -c pytest.ini", "environment assignment named like the interpreter"),
    ("pytest -c pytest.ini", "another program"),
    ("python3-config --cflags", "another program named like it"),
    ("which python3", "lookup"),
    ("echo done", "no interpreter"),
]


@pytest.mark.parametrize(("command", "words"), RUNS)
def test_a_command_that_starts_inline_python_is_found_with_the_words_that_start_it(command: str, words: str) -> None:
    assert _found(command) == words


@pytest.mark.parametrize(("command", "why"), NOT_RUNS)
def test_words_that_start_no_inline_python_are_not_found(command: str, why: str) -> None:
    assert _found(command) is None, why


@pytest.mark.parametrize(
    ("command", "words"),
    [
        ("echo go && python3 -c 'print(1)'", "python3 -c"),
        ("echo go && python3 -u -c 'print(1)'", "python3 -u -c"),
        ("echo go && python3 -W ignore -c 'print(1)'", "python3 -W ignore -c"),
        ("echo go && python3.12 -c 'print(1)'", "python3.12 -c"),
        ("python3 -u -c 'print(1)'", "python3 -u -c"),
        ("uv run python -c 'print(1)' | head", "python -c"),
        ("bash -c \"cd d && python3.12 -uc 'print(1)'\"", "python3.12 -uc"),
    ],
)
def test_the_refusal_names_the_words_that_started_the_run(command: str, words: str) -> None:
    """The evidence is the interpreter, its options and ``-c``: the words of the run the refusal stops."""
    threat = _refusal(command)

    assert threat is not None
    assert threat.category == "dangerous_command"
    assert threat.evidence == words


@pytest.mark.parametrize(
    "command",
    [
        'echo "use python3 -c here"',
        'git commit -m "docs: stop wrapping python3 -c in bash"',
        'grep "python3 -c " README.md',
        "ls # python3 -c x",
        "cat > note.md <<EOF\nnever python3 -c here\nEOF",
        "python3 -m pytest -c pytest.ini",
    ],
)
def test_text_that_only_names_python_c_is_not_refused(command: str) -> None:
    assert _refusal(command) is None


def test_the_first_run_of_a_line_is_the_one_reported() -> None:
    assert _found("python3 -u -c 'a' && python3.12 -c 'b'") == "python3 -u -c"


def test_a_payload_glued_to_the_flag_is_not_part_of_the_words_reported() -> None:
    assert _found("python3 -c\"import os; os.system('x')\"") == "python3 -c"


def test_a_line_may_hold_no_command_lines() -> None:
    assert find_inline_python(()) is None
    assert find_inline_python(("",)) is None


class TestWorkIsBounded:
    """The reader runs on every command line the analyzer judges, so no shape of line may make it stall."""

    # CPU seconds, so a busy machine cannot fail the test. Far above the milliseconds the reader needs, far below the
    # stall a quadratic scan of these shapes causes.
    BUDGET_SECONDS = 1.0

    def _read_timed(self, command: str) -> tuple[str | None, float]:
        started = time.process_time()
        run = find_inline_python((command,))
        return run, time.process_time() - started

    def test_option_values_naming_the_interpreter_are_read_in_one_pass(self) -> None:
        """Every ``-W python3`` pair is a value, so the words of a hostile line are read once, not once per pair."""
        run, seconds = self._read_timed("python3 " + "-W python3 " * 20_000 + "script.py")

        assert run is None
        assert seconds < self.BUDGET_SECONDS

    def test_a_long_line_of_interpreter_names_is_read_in_linear_time(self) -> None:
        run, seconds = self._read_timed("python3 -u " * 20_000 + "-c 'print(1)'")

        assert run == "python3 -u -c"
        assert seconds < self.BUDGET_SECONDS

    def test_thousands_of_heredocs_that_never_close_do_not_stall_the_reader(self) -> None:
        run, seconds = self._read_timed("".join(f"cat <<A{number}\n" for number in range(8_000)))

        assert run is None
        assert seconds < self.BUDGET_SECONDS
