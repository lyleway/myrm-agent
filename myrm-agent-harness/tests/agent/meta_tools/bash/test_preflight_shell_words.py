"""The credential preflight judges the words a shell hands to its programs, not the text that was typed.

``cat .e\\nv`` and ``cat {.env,x}`` open ``.env``, and a script handed to a shell is a command line of its own, so the
protected file is found in every spelling that ends up naming it. A quoted brace list is one literal word and names no
credential. A command too large or too deeply nested to be read in full is refused, never judged on the part read.
"""

from __future__ import annotations

import os

import pytest

from myrm_agent_harness.agent.meta_tools.bash._security.path_guard import check_sensitive_paths
from myrm_agent_harness.core.security.shell_wrapper_peel import MAX_COMMAND_READINGS
from myrm_agent_harness.utils.errors import ToolError

pytestmark = pytest.mark.skipif(os.name != "posix", reason="the words are read the way bash reads them")


@pytest.fixture(autouse=True)
def home(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", "/h")


@pytest.mark.parametrize(
    "command",
    [
        r"cat .e\nv",
        "cat .e'n'v",
        'cat .e"n"v',
        "cat .e\\\nnv",
        "cat {.env,x}",
        "cat {,.}env",
        "cat .{env,x}",
        "cat {,}{,}{,}{,}{,}{,}{,}.env",
        "cat<.env",
        "cat <.env",
        "echo x>.env",
        'cat "$HOME"/.e"n"v',
        "bash -o pipefail -c 'cat .env'",
        "bash -c -l 'cat .env'",
        r"sh -c 'cat .e\nv'",
        "eval 'cat .env'",
        'cat "$(echo .env)"',
        'echo $(cat .e"n"v)',
        "bash <<EOF\ncat .env\nEOF\n",
        'cat <<EOF\n.e"n"v\nEOF\n',
    ],
)
def test_a_protected_file_is_found_in_every_spelling_that_names_it(command: str) -> None:
    with pytest.raises(ToolError, match="is a protected file"):
        check_sensitive_paths(command)


@pytest.mark.parametrize(
    "command",
    [
        "cat '{.env,x}'",
        'cat "{.env,x}"',
        "echo '{.env,x}'",
        "cat 'my notes.txt'",
        "cat README.md",
        "git commit -m 'fix .env handling'",
    ],
)
def test_a_quoted_brace_list_and_ordinary_words_name_no_credential(command: str) -> None:
    check_sensitive_paths(command)


@pytest.mark.parametrize(
    "command",
    [
        "cat " + "{,}" * 8 + "x",
        "; ".join(f"bash -c 'echo {n}'" for n in range(MAX_COMMAND_READINGS + 1)),
    ],
)
def test_a_command_that_cannot_be_read_in_full_is_refused(command: str) -> None:
    with pytest.raises(ToolError, match="too large or too deeply nested"):
        check_sensitive_paths(command)
