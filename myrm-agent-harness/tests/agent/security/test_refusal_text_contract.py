"""The contract between the texts that refuse a script and the reader and the floor they speak for.

A text that tells the model what to change is only as good as its claims: a form it names as rejected must be refused by
the reader, a form it recommends must be read, and a file the floor's text names must be refused by the floor. The
names a text puts in backticks are exactly the names these tables cover, so a name added to a text without a case, or a
form dropped from the vocabulary that a text still recommends, turns a test red.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from myrm_agent_harness.agent.security.path_floor import HUMAN_ONLY_MESSAGE, path_floor_refusal
from myrm_agent_harness.agent.security.ptc_script import UNREADABLE_SCRIPT_REFUSAL, PtcScript, extract_ptc_script
from myrm_agent_harness.agent.security.ptc_script.vocabulary import MODULE_ATTRIBUTES
from myrm_agent_harness.agent.security.types import PathPolicy

_SKILL = "mcp_demo_skill"

# A script the reader reads: each form a text names is added to it, one at a time.
_BASE = f"from skills.{_SKILL} import write\nwrite(path='a')\n"

# What the text says the reader rejects, each with a line of script that spells it.
_REJECTED = {
    "type()": "type(1)",
    "getattr": "getattr(1, 'real')",
    "open": "open('data.txt')",
    "sys": "import sys",
    "inspect": "import inspect",
}
# Named in words, not in backticks: "double-underscore attributes".
_DUNDER_ATTRIBUTE = "(1).__class__"

# What the text says the reader accepts, each with a line of script that spells it (the named import is the base).
_ACCEPTED = {
    "from skills.<skill> import <function>": "",
    "print": "print(1)",
    "len": "len([])",
    "isinstance": "isinstance(1, int)",
    "sorted": "sorted([2, 1])",
}

# What the floor's text says it refuses, each with a path that is one.
_PROTECTED = {
    "AGENTS.md": "AGENTS.md",
    "CLAUDE.md": "CLAUDE.md",
    "git hook files": ".git/hooks/pre-commit",
    "git config files": ".git/config",
}


def _read(source: str) -> PtcScript | None:
    return extract_ptc_script(source)


def _backticked(text: str) -> set[str]:
    return set(re.findall(r"`([^`]+)`", text))


def _floor_message(params: dict[str, object], workspace: Path) -> str | None:
    refusal = path_floor_refusal(params, PathPolicy(), str(workspace))
    return None if refusal is None else refusal.message


class TestTheRefusalOfAScriptThatWasNotRead:
    def test_the_script_the_forms_are_added_to_is_read(self) -> None:
        script = _read(_BASE)

        assert script is not None
        assert script.tools == ((_SKILL, "write"),)

    def test_the_text_names_exactly_the_forms_these_cases_cover(self) -> None:
        assert _backticked(UNREADABLE_SCRIPT_REFUSAL) == set(_REJECTED) | set(_ACCEPTED)

    @pytest.mark.parametrize("snippet", _REJECTED.values(), ids=_REJECTED.keys())
    def test_a_form_it_names_as_rejected_makes_the_reader_refuse_the_script(self, snippet: str) -> None:
        assert _read(_BASE + snippet + "\n") is None

    def test_a_double_underscore_attribute_makes_the_reader_refuse_the_script(self) -> None:
        assert "double-underscore attributes" in UNREADABLE_SCRIPT_REFUSAL
        assert _read(_BASE + _DUNDER_ATTRIBUTE + "\n") is None

    @pytest.mark.parametrize("snippet", _ACCEPTED.values(), ids=_ACCEPTED.keys())
    def test_a_form_it_recommends_is_read(self, snippet: str) -> None:
        script = _read(_BASE + snippet + "\n")

        assert script is not None
        assert script.tools == ((_SKILL, "write"),)

    def test_the_modules_it_lists_are_the_vocabularys_and_each_is_read(self) -> None:
        match = re.search(r"the standard modules (.+?), and builtins", UNREADABLE_SCRIPT_REFUSAL)
        assert match is not None
        listed = match.group(1).split(", ")

        assert listed == sorted(MODULE_ATTRIBUTES)
        for module in listed:
            assert _read(f"import {module}\n{_BASE}") is not None, module

    def test_it_says_that_the_calls_before_the_refused_one_stand_and_what_to_do_instead_of_retrying(self) -> None:
        for sentence in (
            "no approval covers its call",
            "already run and are not undone",
            "do not run the same script again",
            "tell the user instead of retrying",
        ):
            assert sentence in UNREADABLE_SCRIPT_REFUSAL


class TestTheRefusalOfAProtectedFile:
    def test_the_text_names_exactly_the_files_these_cases_cover(self) -> None:
        assert _backticked(HUMAN_ONLY_MESSAGE) == {"AGENTS.md", "CLAUDE.md"}
        assert "git hook and config files" in HUMAN_ONLY_MESSAGE

    @pytest.mark.parametrize("path", _PROTECTED.values(), ids=_PROTECTED.keys())
    def test_a_file_it_names_is_refused_whatever_the_parameter_is_called_and_whatever_the_call_does(
        self, tmp_path: Path, path: str
    ) -> None:
        assert _floor_message({"path": path}, tmp_path) == HUMAN_ONLY_MESSAGE
        assert _floor_message({"note": path}, tmp_path) == HUMAN_ONLY_MESSAGE

    def test_the_refusal_carries_the_ask_that_only_a_person_could_answer(self, tmp_path: Path) -> None:
        refusal = path_floor_refusal({"path": "AGENTS.md"}, PathPolicy(), str(tmp_path))

        assert refusal is not None
        assert refusal.message == HUMAN_ONLY_MESSAGE
        assert refusal.ask is not None

    def test_a_file_it_does_not_name_is_not_refused(self, tmp_path: Path) -> None:
        assert _floor_message({"path": "notes.txt"}, tmp_path) is None
