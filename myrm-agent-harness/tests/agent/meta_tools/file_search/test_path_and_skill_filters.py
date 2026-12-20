"""Tests for path_hint and skill_path_filter."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from langchain_core.runnables import RunnableConfig

from myrm_agent_harness.agent.meta_tools.file_search import path_hint
from myrm_agent_harness.agent.meta_tools.file_search.path_hint import (
    format_path_not_found_hint,
    levenshtein_distance_bounded,
    mcp_namespace_error,
    suggest_similar_paths,
)
from myrm_agent_harness.agent.meta_tools.file_search.skill_path_filter import (
    get_disabled_skill_roots,
    is_under_disabled_skill_root,
)
from myrm_agent_harness.core.security.path import is_blocked_device_path


def test_suggest_similar_paths_finds_close_name(tmp_path: Path) -> None:
    target = tmp_path / "redme.md"
    (tmp_path / "readme.md").write_text("hello", encoding="utf-8")
    suggestions = suggest_similar_paths(str(target))
    assert any("readme.md" in s for s in suggestions)


def test_format_path_not_found_hint_without_suggestions() -> None:
    hint = format_path_not_found_hint("/a/missing.py", [])
    assert "does not exist" in hint
    assert "Did you mean" not in hint


def test_format_path_not_found_hint_with_suggestions() -> None:
    hint = format_path_not_found_hint("/a/missing.py", ["/a/main.py"])
    assert "Did you mean" in hint
    assert "/a/main.py" in hint


@pytest.mark.parametrize("path", ["/mcp", "/mcp/", "/mcp/k8s_skill", " /mcp/k8s_skill/list_pods.md "])
def test_mcp_namespace_error_names_the_tool_that_reads_it(path: str) -> None:
    message = mcp_namespace_error(path)
    assert message is not None
    assert "file_read_tool" in message
    assert "/mcp/<skill_name>/<function_name>.md" in message
    assert "skill_select_tool" not in message  # the skill directory read through file_read_tool lists the names
    assert "file_read_tool on `/mcp/<skill_name>` lists every function name of a skill, one page at a time" in message


@pytest.mark.parametrize("path", ["mcp", "/mcpfoo", "/workspace/mcp/a.md", ".", "src/mcp", ""])
def test_mcp_namespace_error_ignores_other_paths(path: str) -> None:
    assert mcp_namespace_error(path) is None


def test_suggest_similar_paths_empty_basename() -> None:
    assert suggest_similar_paths("/") == []


def test_is_under_disabled_skill_root_empty_roots() -> None:
    assert not is_under_disabled_skill_root("/any/path", [])


def test_is_under_disabled_skill_root_prefix() -> None:
    roots = ["/workspace/skills/disabled-skill"]
    assert is_under_disabled_skill_root("/workspace/skills/disabled-skill/SKILL.md", roots)
    assert not is_under_disabled_skill_root("/workspace/src/main.py", roots)


def test_get_disabled_skill_roots_from_config() -> None:
    config: RunnableConfig = {"configurable": {"context": {"disabled_skill_roots": ["/skills/off"]}}}
    assert get_disabled_skill_roots(config) == ["/skills/off"]


def test_get_disabled_skill_roots_empty_when_missing() -> None:
    assert get_disabled_skill_roots(None) == []
    assert get_disabled_skill_roots({"configurable": {"context": {}}}) == []


def test_is_under_disabled_skill_root_exact_match() -> None:
    roots = ["/workspace/skills/off"]
    assert is_under_disabled_skill_root("/workspace/skills/off", roots)


def test_levenshtein_distance_bounded() -> None:
    assert levenshtein_distance_bounded("readme.md", "readme.md", max_dist=2) == 0
    assert levenshtein_distance_bounded("redme.md", "readme.md", max_dist=2) == 1
    assert levenshtein_distance_bounded("readm.md", "readme.md", max_dist=2) == 1
    assert levenshtein_distance_bounded("rdme.md", "readme.md", max_dist=2) == 2
    # Distance > 2 returns max_dist + 1
    assert levenshtein_distance_bounded("completely_different.py", "readme.md", max_dist=2) == 3


def test_suggest_similar_paths_levenshtein_ranking(tmp_path: Path) -> None:
    (tmp_path / "main_controller.py").write_text("", encoding="utf-8")
    (tmp_path / "main_controller_test.py").write_text("", encoding="utf-8")

    # 1-edit typo
    suggestions = suggest_similar_paths(str(tmp_path / "main_contorller.py"))
    assert len(suggestions) > 0
    assert suggestions[0].endswith("main_controller.py")


def test_suggest_similar_paths_checks_for_devices_only_on_close_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "d"
    directory.mkdir()
    for index in range(300):
        (directory / f"file_{index:03d}.log").touch()
    near = directory / "readme.mx"
    near.touch()
    checked: list[str] = []

    def spy(candidate: str) -> bool:
        checked.append(candidate)
        return is_blocked_device_path(candidate)

    monkeypatch.setattr(path_hint, "is_blocked_device_path", spy)

    assert suggest_similar_paths(str(directory / "readme.md")) == [str(near)]
    assert checked == [str(near)]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes are not available")
def test_suggest_similar_paths_never_suggests_a_named_pipe(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "report_final.md")
    (tmp_path / "report_finale.md").touch()

    suggestions = suggest_similar_paths(str(tmp_path / "report_final.mdd"))

    assert [Path(path).name for path in suggestions] == ["report_finale.md"]


def test_path_hint_edge_cases(tmp_path: Path) -> None:
    # Bounded distance with longer s1
    assert levenshtein_distance_bounded("longstringtest", "short", max_dist=2) == 3
    assert levenshtein_distance_bounded("abcde", "abxye", max_dist=1) == 2

    # Grandparent search
    sub = tmp_path / "level1" / "level2"
    sub.mkdir(parents=True)
    (tmp_path / "level1" / "root_target.py").write_text("", encoding="utf-8")
    suggs = suggest_similar_paths(str(sub / "root_targt.py"))
    assert any("root_target.py" in s for s in suggs)

    # Fallback to SequenceMatcher when distance > 2
    (tmp_path / "complex_algorithm_solver.py").write_text("", encoding="utf-8")
    fallback_suggs = suggest_similar_paths(str(tmp_path / "complex_algorithm_engine.py"))
    assert isinstance(fallback_suggs, list)

    # Non-existent directory
    assert suggest_similar_paths("/non/existent/deep/dir/file.py") == []

    # Levenshtein distance longer s1 shorter s2
    assert levenshtein_distance_bounded("a", "abcde", max_dist=2) == 3
    assert levenshtein_distance_bounded("abc", "a", max_dist=1) == 2
