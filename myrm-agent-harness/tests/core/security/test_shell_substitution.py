"""The substitution scan reads what the shell runs inside ``$(...)`` and backticks, past the quoting around it.

Every reader that judges a command's substitutions (the prefix peel, the command readings, the risk classifier)
rests on this scan, so each place it must not look, and each nesting it must reach, is pinned here.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.core.security.shell_substitution import substitution_bodies


class TestSubstitutionScan:
    @pytest.mark.parametrize("command", ["echo $(", "echo $(echo no-close", "echo `", "echo `no-close"])
    def test_an_unclosed_substitution_yields_nothing(self, command: str) -> None:
        assert substitution_bodies(command) == []

    def test_a_backslash_escape_is_not_a_substitution(self) -> None:
        assert substitution_bodies(r"echo \$(ls)") == []

    def test_a_single_quoted_substitution_is_literal(self) -> None:
        assert substitution_bodies("echo '$(ls)'") == []

    def test_a_quote_inside_a_body_does_not_end_it(self) -> None:
        """``$(echo ')')`` is one substitution; the ``)`` inside the quotes does not close it."""
        assert substitution_bodies("echo $(echo ')')") == ["echo ')'"]

    def test_an_escaped_backtick_does_not_end_a_backtick_substitution(self) -> None:
        assert substitution_bodies(r"echo `a\`b`") == [r"a\`b"]

    def test_arithmetic_is_not_a_command_but_a_nested_substitution_is(self) -> None:
        assert substitution_bodies("echo $((1 + 2))") == []
        assert substitution_bodies("echo $(( $(date +%s) + 1 ))") == ["date +%s"]
