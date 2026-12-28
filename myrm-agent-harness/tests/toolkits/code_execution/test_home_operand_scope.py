"""The home directory, deleted whole or by all of its top-level entries, is refused however it is spelled.

A path below the home directory is the path layer's to judge: ``rm -rf ~/projects/app/build`` passes the analyzer, and
the path layer allows it inside a workspace under the home directory and refuses ``rm -rf ~/cache/build`` outside it.
When the workspace is the home directory itself, the analyzer is the only gate for the home directory, so the refusal
must hold there too.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.code_execution.security.home_directory_delete import HOME_DIRECTORY_DELETE
from myrm_agent_harness.toolkits.code_execution.security.shell_command_analyzer import analyze_command, has_block_threat
from myrm_agent_harness.toolkits.code_execution.security.validator import validate_command

_HOME = Path.home()
_WORKSPACE = _HOME / "projects" / "app"

# The home directory itself, and all of its top-level entries, in each spelling the shell expands.
_HOME_DELETES = (
    "rm -rf ~",
    "rm -rf ~/",
    "rm -rf ~//",
    "rm -rf ~/./",
    "rm -rf ~/projects/..",
    "rm -rf ~/projects/app/../..",
    "rm -rf ~/*",
    "rm -rf ~/**",
    "rm -rf ~//*/",
    "rm -rf ~/.*",
    "rm -rf ~/.[!.]*",
    "rm -rf ~/*/..",
    "rm -rf $HOME",
    "rm -rf $HOME/",
    "rm -rf $HOME/*",
    "rm -rf $HOME/.*",
    'rm -rf "$HOME"',
    'rm -rf "$HOME"/',
    'rm -rf "$HOME"/*',
    'rm -rf "$HOME/"*',
    'rm -rf $HOME"/"*',
    "rm -rf {~,/tmp/x}",
    f"rm -rf {_HOME}",
    f"rm -rf {_HOME}/*",
    f"rm -rf {_HOME.parent}",
    f"rm -rf {_HOME.parent}/*",
    "rm --recursive --force ~/",
    "rm --force --recursive $HOME",
    "rm ~ -rf",
    "rm ~/ -rf",
    "rm -- ~",
    "find ~ -name x -delete",
    "find -L ~ -name x -delete",
    "find ~/ -type f -delete",
    "find $HOME -type f -delete",
    "find ~ -name x -exec rm {} +",
    "find ~ -print0 | xargs -0 rm",
    'find ~ -name x | while read f; do rm "$f"; done',
    "sudo rm -rf ~",
    "command rm -rf ~",
    "sh -c 'rm -rf ~'",
    "(rm -rf ~)",
    "if true; then (find ~ -delete); fi",
    "{ (find ~ -delete); }",
)

# The same deletions with ``${HOME}``, which the rule against parameter expansion refuses on its own.
_HOME_DELETES_BY_PARAMETER = ("rm -rf ${HOME}", "rm -rf ${HOME}/*", 'rm -rf "${HOME}"', "find ${HOME} -delete")

# Below the home directory, or a name that is not the home: the analyzer leaves these to the path layer.
_BELOW_HOME = (
    "rm -rf ~/projects/app/build",
    "rm -rf $HOME/projects/app/build",
    "rm -rf ~/projects/app/build.bak",
    "rm -rf ~/projects/app/*",
    "rm -rf ~/projects/app/..",
    "rm -rf ~/cache/build",
    "rm -rf ~/.cache/build",
    'rm -rf "~"',
    "rm -rf '~/projects/app/build'",
    "rm -rf '$HOME'",
    'rm -rf "$HOME/projects/app/build"',
    "find ~/projects/app -name '*.tmp' -delete",
    "find $HOME/projects/app -type d -empty -delete",
    "find ~/projects/app -name x | xargs rm",
    "find ~ -name '*.log' -print",
)

# Names of the home directory that a command only reads or writes as text: nothing is deleted.
_DATA_ONLY = (
    'echo "rm -rf ~"',
    'git commit -m "rm -rf ~"',
    "cat <<'EOF'\nrm -rf ~\nEOF",
)


def _home_threats(command: str) -> list[str]:
    return [threat.detail for threat in analyze_command(command) if threat.detail == HOME_DIRECTORY_DELETE]


@pytest.mark.parametrize("command", _HOME_DELETES)
def test_the_home_directory_is_refused_in_every_spelling(command: str) -> None:
    assert _home_threats(command) == [HOME_DIRECTORY_DELETE]


@pytest.mark.parametrize("command", _HOME_DELETES_BY_PARAMETER)
def test_a_home_deletion_written_with_braces_is_refused(command: str) -> None:
    assert has_block_threat(command) is not None


@pytest.mark.parametrize("command", _BELOW_HOME + _DATA_ONLY)
def test_a_path_below_the_home_or_a_data_text_is_left_to_the_path_layer(command: str) -> None:
    assert _home_threats(command) == []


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


@pytest.mark.parametrize("command", _HOME_DELETES + _HOME_DELETES_BY_PARAMETER)
def test_the_home_directory_is_refused_when_the_workspace_is_the_home_directory(command: str) -> None:
    result = validate_command(command, workspace_path=_HOME)

    assert not result.is_safe
