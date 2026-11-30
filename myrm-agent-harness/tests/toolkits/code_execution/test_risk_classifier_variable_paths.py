"""A read-only command is SAFE only when where it reads can be told from its text.

``cat $d/credentials`` lands wherever ``d`` points, and no text check can place it, so it needs a decision. A variable
inside a path, in a sentence or standing alone leaves the path under the working directory, ``$HOME`` is a known place
that the path whitelist judges, and ``$PWD`` and ``$(pwd)`` name the working directory like a relative path.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.code_execution.security.risk_classifier import (
    CommandRiskLevel,
    classify_command_risk,
    classify_segment_risk_detail,
)


@pytest.mark.parametrize(
    "command",
    [
        "cat $d/x",
        'cat "$d"/x',
        "cat ${d}/x",
        "cat $OLDPWD/x",
        "cat $(whoami)/x",
        "cat `whoami`/x",
        "grep --file=$d/x pat",
        "head -n1 $d/x",
        "ls $d/",
        "ls src/ | cat $d/x",
        "cat /etc/hosts $d/x",
    ],
)
def test_a_path_that_starts_with_a_variable_needs_a_decision(command: str) -> None:
    assert classify_command_risk(command) is CommandRiskLevel.UNKNOWN


def test_the_reason_is_the_one_a_flag_list_that_cannot_be_read_gets() -> None:
    assert classify_segment_risk_detail("cat $d/x") == (CommandRiskLevel.UNKNOWN, "invalid_flags")


@pytest.mark.parametrize(
    "command",
    [
        "cat build/x",
        "cat src/$name",
        'echo "cost: $price/unit"',
        "cat $HOME/x",
        "cat ${HOME}/x",
        'cat "$HOME"/x',
        "grep --file=$HOME/x pat",
        "cat $PWD/x",
        "cat ${PWD}/x",
        'cat "$PWD"/x',
        "cat $(pwd)/x",
        "cat `pwd`/x",
        "grep --file=$PWD/x pat",
        "echo $PATH",
        "ls $d",
        "cat '$d/x'",
        r"cat \$d/x",
    ],
)
def test_a_known_place_a_variable_inside_a_path_and_literal_text_stay_safe(command: str) -> None:
    assert classify_command_risk(command) is CommandRiskLevel.SAFE
