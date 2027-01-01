"""An awk program that runs a command or opens a socket is refused, whatever its quoting.

awk's own text is what the program does, so the escape is read from the program's words. The logical ``||``, a pipe
inside a string and an awk program that only computes stay allowed.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.code_execution.security.awk_program_escape import AWK_PROGRAM_ESCAPE
from myrm_agent_harness.toolkits.code_execution.security.shell_command_analyzer import analyze_command, has_block_threat


@pytest.mark.parametrize(
    "command",
    [
        "awk 'BEGIN {system(\"id\")}'",
        "gawk 'BEGIN{system(\"sh\")}'",
        "awk -F: '{system(\"sh\")}' /etc/passwd",
        "awk '{print | \"sh\"}' input.txt",
        "awk 'BEGIN{print \"id\" | getline x; print x}'",
        "awk 'BEGIN{cmd = \"id\"; cmd | getline x}'",
        'awk \'BEGIN{print "x" |& "sh"}\'',
        'awk \'BEGIN{c = "/inet/tcp/0/10.0.0.1/4444"; print "x" |& c}\'',
        'awk \'BEGIN{print "x" > "/dev/tcp/10.0.0.1/4444"}\'',
        "awk 'BEGIN{print \"x\" | cmd}'",
        "sudo awk 'BEGIN{system(\"id\")}'",
    ],
)
def test_an_awk_program_that_starts_a_command_or_opens_a_socket_is_refused(command: str) -> None:
    assert AWK_PROGRAM_ESCAPE in [threat.detail for threat in analyze_command(command)]


@pytest.mark.parametrize(
    "command",
    [
        "awk '{print $1}' app.log",
        "awk -F: '{print $1}' /etc/passwd | sort",
        "awk '{print $1 \" | \" $2}' app.log",
        'awk \'$1 == "a" || $2 == "b"\' app.log',
        "awk 'BEGIN {x = 1; print x}'",
        "cat app.log | awk '/error/ {n++} END {print n}'",
        "git commit -m 'awk system(x)'",
    ],
)
def test_an_awk_program_that_only_computes_or_prints_is_allowed(command: str) -> None:
    assert has_block_threat(command) is None
