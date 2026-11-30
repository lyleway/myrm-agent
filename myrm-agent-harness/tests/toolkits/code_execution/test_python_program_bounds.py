"""Tests for python_program's running time — no shape of command may make the reader stall."""

import time

import pytest

from myrm_agent_harness.toolkits.code_execution.python_program import PythonProgram, read_python_program


class TestWorkIsBounded:
    """The reader runs on every command the bash tool receives, so no shape of command may make it stall."""

    # CPU seconds, so a busy machine cannot fail the test. Far above the milliseconds the reader needs, far below the
    # stall a quadratic or exponential scan of these shapes causes.
    BUDGET_SECONDS = 1.0

    @staticmethod
    def _read_timed(command: str) -> tuple[PythonProgram | None, float]:
        started = time.process_time()
        program = read_python_program(command)
        return program, time.process_time() - started

    def test_a_long_run_of_cd_lines_in_front_of_other_text_is_read_in_linear_time(self):
        program, seconds = self._read_timed(("cd a\n\n\n" * 18) + "X python3 -c 'print(1)'")
        assert program is None
        assert seconds < self.BUDGET_SECONDS

    def test_a_long_chain_of_cd_statements_is_read_in_linear_time(self):
        program, seconds = self._read_timed(("cd a && " * 2000) + "python3 -c 'print(1)'")
        assert program is not None
        assert program.code == "print(1)"
        assert seconds < self.BUDGET_SECONDS

    def test_a_run_of_blanks_after_a_written_file_is_read_in_linear_time(self):
        program, seconds = self._read_timed("cat > job.py <<'EOF'\nprint(1)\nEOF\n" + " " * 100_000 + "x")
        assert program is None
        assert seconds < self.BUDGET_SECONDS

    @pytest.mark.parametrize("opener", ["python3 <<A\nx\n", "cat > a.py <<A\nx\n"])
    def test_thousands_of_heredoc_openers_without_a_closing_marker_do_not_stall(self, opener):
        program, seconds = self._read_timed(opener * 10_000)
        assert program is None
        assert seconds < self.BUDGET_SECONDS

    def test_a_command_with_more_heredoc_openers_than_any_program_needs_is_a_shell_command(self):
        def command_with(openers: int) -> str:
            return "python3 <<'EOF'\nprint(1)\n" + "# <<\n" * (openers - 1) + "EOF"

        assert read_python_program(command_with(32)) is not None
        assert read_python_program(command_with(33)) is None
