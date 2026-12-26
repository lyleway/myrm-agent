"""The home operand is the home directory and its top level; a path below it is the path layer's to judge.

``rm -rf ~`` and ``rm -rf ~/*`` take the whole home and the rule table refuses them. ``rm -rf ~/projects/app/build``
names a path below the home: the rule table lets it pass and the path layer judges it against the workspace, which
here sits under the real home directory.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.code_execution.security.shell_command_analyzer import has_block_threat
from myrm_agent_harness.toolkits.code_execution.security.validator import validate_command

_WORKSPACE = Path.home() / "projects" / "app"


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf ~",
        "rm -rf ~/",
        "rm -rf ~/*",
        "rm -rf ~/**",
        "rm -rf ~//*/",
        "rm -rf $HOME",
        "rm -rf $HOME/",
        "rm -rf $HOME/*",
        "rm -rf ${HOME}",
        "rm -rf ${HOME}/*",
        "rm --recursive --force ~/",
        "rm --force --recursive $HOME",
        "rm ~ -rf",
        "rm ~/ -rf",
        "rm ${HOME} -rf",
        "find ~ -name x -delete",
        "find ~/ -type f -delete",
        "find $HOME -type f -delete",
        "find ${HOME} -mindepth 1 -delete",
    ],
)
def test_the_whole_home_is_refused_by_the_rule_table(command: str) -> None:
    assert has_block_threat(command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf ~/projects/app/build",
        "rm -rf $HOME/projects/app/build",
        "rm -rf ~/projects/app/build.bak",
        "rm -rf ~/projects/app/*",
        "rm -rf ~/cache/build",
        'rm -rf "~"',
        "rm -rf '~/projects/app/build'",
        'rm -rf "$HOME/projects/app/build"',
        "find ~/projects/app -name '*.tmp' -delete",
        "find $HOME/projects/app -type d -empty -delete",
    ],
)
def test_a_path_below_the_home_is_left_to_the_path_layer(command: str) -> None:
    assert has_block_threat(command) is None


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf ~/projects/app/build",
        "rm -rf $HOME/projects/app/build",
        "find ~/projects/app -name '*.tmp' -delete",
    ],
)
def test_the_path_layer_allows_a_delete_inside_the_workspace_under_the_home(command: str) -> None:
    result = validate_command(command, workspace_path=_WORKSPACE)

    assert result.is_safe, result.reason


def test_the_path_layer_refuses_a_delete_under_the_home_outside_the_workspace() -> None:
    result = validate_command("rm -rf ~/cache/build", workspace_path=_WORKSPACE)

    assert not result.is_safe
    assert result.reason is not None
    assert result.reason.startswith("Access denied")
