"""The per-file cap on non-code matches: exact when it cuts, the same for a directory search and a named file."""

from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_harness.agent.meta_tools.file_search._formatter import NON_CODE_MATCH_CAP, format_grep_results
from tests.agent.meta_tools.file_search.search_probe import SearchRunner

type Rows = list[dict[str, str | int]]

HOW_TO_READ = "(narrow the pattern, or read the file with file_read_tool by line range)"


def _rows(file: str, count: int) -> Rows:
    return [{"file": file, "line": line, "content": f"hit {line}", "type": "match"} for line in range(1, count + 1)]


def _shown_hits(output: str) -> int:
    return sum(1 for line in output.splitlines() if "hit " in line and "omitted" not in line)


def _note(omitted: int, file: str, first_omitted_line: int) -> str:
    return f"... {omitted} more non-code matches omitted in {file} from line {first_omitted_line} {HOW_TO_READ}"


class TestFormatter:
    @pytest.mark.parametrize("total", [NON_CODE_MATCH_CAP + 1, NON_CODE_MATCH_CAP + 2, 10, 60])
    def test_the_omitted_count_is_every_match_that_is_not_shown(self, total: int) -> None:
        output = format_grep_results(_rows("notes.md", total), "hit", 1, 100)

        assert _shown_hits(output) == NON_CODE_MATCH_CAP
        assert _note(total - NON_CODE_MATCH_CAP, "notes.md", NON_CODE_MATCH_CAP + 1) in output

    def test_exactly_the_cap_hides_nothing_and_says_nothing(self) -> None:
        output = format_grep_results(_rows("notes.md", NON_CODE_MATCH_CAP), "hit", 1, 100)

        assert _shown_hits(output) == NON_CODE_MATCH_CAP
        assert "omitted" not in output

    def test_context_rows_are_not_matches(self) -> None:
        rows: Rows = []
        for line in range(1, 11, 2):
            rows.append({"file": "notes.md", "line": line, "content": f"hit {line}", "type": "match"})
            rows.append({"file": "notes.md", "line": line + 1, "content": "around", "type": "context"})

        output = format_grep_results(rows, "hit", 1, 100)

        assert _shown_hits(output) == NON_CODE_MATCH_CAP
        assert _note(5 - NON_CODE_MATCH_CAP, "notes.md", 7) in output

    @pytest.mark.parametrize("file", ["notes.md", "package.json", "yarn.lock"])
    def test_every_kind_of_non_code_file_is_capped(self, file: str) -> None:
        output = format_grep_results(_rows(file, 40), "hit", 1, 100)

        assert _shown_hits(output) == NON_CODE_MATCH_CAP
        assert _note(40 - NON_CODE_MATCH_CAP, file, NON_CODE_MATCH_CAP + 1) in output

    def test_the_result_cap_and_the_file_cap_apply_together(self) -> None:
        output = format_grep_results(_rows("notes.md", 8), "hit", 1, 5)

        assert _shown_hits(output) == NON_CODE_MATCH_CAP
        assert _note(5 - NON_CODE_MATCH_CAP, "notes.md", NON_CODE_MATCH_CAP + 1) in output
        assert "limited to first 5 results" in output

    def test_a_code_file_is_never_capped(self) -> None:
        output = format_grep_results(_rows("service.py", 10), "hit", 1, 100)

        assert _shown_hits(output) == 10
        assert "omitted" not in output


class TestGrepTool:
    async def test_a_search_over_a_directory_caps_each_non_code_file(
        self, tmp_path: Path, run_grep: SearchRunner
    ) -> None:
        (tmp_path / "notes.md").write_text("".join(f"hit {i}\n" for i in range(8)))

        output = await run_grep(tmp_path, "hit")

        assert _shown_hits(output) == NON_CODE_MATCH_CAP
        assert _note(8 - NON_CODE_MATCH_CAP, "notes.md", NON_CODE_MATCH_CAP + 1) in output

    async def test_naming_the_file_as_the_path_caps_it_the_same_way(
        self, tmp_path: Path, run_grep: SearchRunner
    ) -> None:
        (tmp_path / "notes.md").write_text("".join(f"hit {i}\n" for i in range(8)))

        output = await run_grep(tmp_path, "hit", path="notes.md")

        assert _shown_hits(output) == NON_CODE_MATCH_CAP
        assert _note(8 - NON_CODE_MATCH_CAP, "notes.md", NON_CODE_MATCH_CAP + 1) in output

    async def test_the_note_names_the_line_where_the_hidden_matches_start(
        self, tmp_path: Path, run_grep: SearchRunner
    ) -> None:
        (tmp_path / "notes.md").write_text("".join(f"hit {i}\nfiller\n" for i in range(8)))

        output = await run_grep(tmp_path, "hit", path="notes.md")

        assert _shown_hits(output) == NON_CODE_MATCH_CAP
        assert _note(8 - NON_CODE_MATCH_CAP, "notes.md", 2 * NON_CODE_MATCH_CAP + 1) in output
