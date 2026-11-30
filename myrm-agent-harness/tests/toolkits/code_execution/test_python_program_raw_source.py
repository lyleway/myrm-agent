"""Tests for python_program on raw Python source — what imports a skill or a built-in tool is carried as it is."""

import pytest

from myrm_agent_harness.toolkits.code_execution.python_program import extract_python_from_bash

SKILL_CALL = "from skills.x_skill import y; y()"


class TestPythonSourceThatImportsASkill:
    """Raw source reaches the skill runtime; shell text that only mentions a skill import does not."""

    @pytest.mark.parametrize(
        "command",
        [
            SKILL_CALL,
            "from skills.x_skill import y\ny()",
            "import skills.x_skill as s\ns.y()",
            "from tools.notify import send\nsend('x')",
            "# call it\nfrom skills.x_skill import y\ny()",
            "from skills.x_skill import y\nr = await y()\nprint(r)",
            "import os\nfrom skills.x_skill import y\nprint(os.getcwd())\ny()",
            "from skills.x_skill import y\ny(  ",
        ],
        ids=[
            "one-line",
            "two-lines",
            "bare-import",
            "tools",
            "comment-first",
            "await",
            "import-first",
            "typo-after-import",
        ],
    )
    def test_python_source_is_carried_as_it_is(self, command):
        assert extract_python_from_bash(command) == command

    @pytest.mark.parametrize(
        "command",
        [
            f'python3 -c "{SKILL_CALL}" && echo done',
            f'echo hi && python3 -c "{SKILL_CALL}"',
            f'python3 -c "{SKILL_CALL}" | head -5',
            f'python3 -c "{SKILL_CALL}"; echo done',
            f'/usr/bin/python3 -c "{SKILL_CALL}"',
            f'env python3 -c "{SKILL_CALL}"',
            f'uv run python -c "{SKILL_CALL}"',
            f'PYTHONPATH=. python3 -c "{SKILL_CALL}"',
            f'cd /ws && ls && python3 -c "{SKILL_CALL}"',
            f"python3 - <<'PY'\n{SKILL_CALL}\nPY\necho done",
            f"cat > j.py <<'EOF'\n{SKILL_CALL}\nEOF\npython3 j.py && echo done",
            'grep -rn "from skills.x_skill import" .',
            "printf 'from skills.x_skill import y\\ny()' | python3 -",
            "cat > notes.txt <<'EOF'\nfrom skills.x_skill import y\nEOF",
            "cat > notes.txt <<EOF\nfrom skills.x_skill import y\nEOF",
            "cat <<'EOF' > notes.txt\nfrom skills.x_skill import y\nEOF",
            "cat > notes.txt <<-EOF\nfrom skills.x_skill import y\nEOF",
            "cat broken\nfrom skills.daily_briefing_skill import run",
        ],
    )
    def test_a_shell_command_that_mentions_a_skill_import_carries_no_python(self, command):
        """The shell command goes to the shell whole; it is never run as Python source, nor reduced to a payload."""
        assert extract_python_from_bash(command) is None

    def test_source_that_does_not_open_like_python_is_left_to_the_shell_like_any_other_malformed_text(self):
        assert extract_python_from_bash("r = []\nfrom skills.x_skill import y\ny(  ") is None
