"""Tests for snapshot_diff.py uncovered branches: render_diff, fold threshold, reset, diff text."""

from __future__ import annotations

import itertools
import logging
from dataclasses import dataclass
from types import MappingProxyType, SimpleNamespace

import pytest

from myrm_agent_harness.toolkits.browser.session import snapshot_diff
from myrm_agent_harness.toolkits.browser.session.snapshot_diff import (
    _IDENTICAL_NOTICE,
    DiffOutput,
    SnapshotDiffEngine,
)
from myrm_agent_harness.toolkits.browser.session.snapshot_result import SnapshotResult
from myrm_agent_harness.toolkits.browser.snapshot import SnapshotMeta


@dataclass
class FakeRefInfo:
    role: str
    name: str


class TestSnapshotDiffEngine:
    def test_reset_clears_state(self) -> None:
        engine = SnapshotDiffEngine()
        engine.update_baseline("line1\nline2", {"e1": FakeRefInfo("button", "Submit")})
        assert engine.has_baseline()
        engine.reset()
        assert not engine.has_baseline()

    def test_has_baseline_empty(self) -> None:
        engine = SnapshotDiffEngine()
        assert not engine.has_baseline()

    def test_has_baseline_after_update(self) -> None:
        engine = SnapshotDiffEngine()
        engine.update_baseline("line1", {})
        assert engine.has_baseline()

    def test_diff_text_insert_delete(self) -> None:
        engine = SnapshotDiffEngine()
        engine.update_baseline("line1\nline2\nline3", {})
        result = engine.compute_diff("line1\nlineNew\nline3", {}, max_tokens=0, chars_per_token=4).diff_text
        assert "+" in result or "-" in result

    def test_diff_text_replace(self) -> None:
        engine = SnapshotDiffEngine()
        engine.update_baseline("old_content", {})
        result = engine.compute_diff("new_content", {}, max_tokens=0, chars_per_token=4).diff_text
        assert "+" in result

    def test_diff_text_no_change(self) -> None:
        engine = SnapshotDiffEngine()
        engine.update_baseline("same\ncontent", {})
        result = engine.compute_diff("same\ncontent", {}, max_tokens=0, chars_per_token=4).diff_text
        assert "diff" in result.lower()

    def test_diff_text_fold_long_equal(self) -> None:
        lines = "\n".join(f"line{i}" for i in range(20))
        engine = SnapshotDiffEngine()
        engine.update_baseline(lines, {})
        new_lines = "new_first\n" + "\n".join(f"line{i}" for i in range(1, 20))
        result = engine.compute_diff(new_lines, {}, max_tokens=0, chars_per_token=4).diff_text
        assert "unchanged" in result

    def test_diff_text_interactive_changes(self) -> None:
        engine = SnapshotDiffEngine()
        old_refs = {"e1": FakeRefInfo("button", "Submit"), "e2": FakeRefInfo("link", "Home")}
        engine.update_baseline("button Submit\nlink Home", old_refs)
        new_refs = {"e3": FakeRefInfo("button", "Submit"), "e4": FakeRefInfo("button", "New")}
        result = engine.compute_diff("button Submit\nbutton New", new_refs, max_tokens=0, chars_per_token=4).diff_text
        assert "New interactive" in result or "Removed interactive" in result

    def test_diff_text_unchanged_interactive(self) -> None:
        engine = SnapshotDiffEngine()
        old_refs = {"e1": FakeRefInfo("button", "OK")}
        engine.update_baseline("button OK", old_refs)
        result = engine.compute_diff("button OK\nnew line", old_refs, max_tokens=0, chars_per_token=4).diff_text
        assert "Unchanged interactive: e1" in result

    def test_an_element_keeps_its_ref_when_its_label_changes(self) -> None:
        # A container is labelled by its text, so the label changes with the text; the ref, and so the element, stays.
        engine = SnapshotDiffEngine()
        old_refs = {"e1": FakeRefInfo("main", "A"), "e2": FakeRefInfo("button", "Buy")}
        engine.update_baseline("main A\nbutton Buy", old_refs)
        new_refs = {"e1": FakeRefInfo("main", "B A"), "e2": FakeRefInfo("button", "Buy")}
        result = engine.compute_diff("main B A\nbutton Buy", new_refs, max_tokens=0, chars_per_token=4).diff_text
        assert "Unchanged interactive: e1, e2" in result
        assert "New interactive" not in result
        assert "Removed interactive" not in result

    def test_a_re_created_element_is_new_and_the_old_one_removed(self) -> None:
        engine = SnapshotDiffEngine()
        engine.update_baseline("button Buy", {"e1": FakeRefInfo("button", "Buy")})
        new_refs = {"e9": FakeRefInfo("button", "Buy")}
        result = engine.compute_diff("button Buy\nnew line", new_refs, max_tokens=0, chars_per_token=4).diff_text
        assert 'New interactive: e9 (button "Buy")' in result
        assert 'Removed interactive: (button "Buy")' in result
        assert "Unchanged interactive" not in result

    def test_elements_sharing_role_and_name_are_told_apart(self) -> None:
        engine = SnapshotDiffEngine()
        old_refs = {"e1": FakeRefInfo("link", "Open"), "e2": FakeRefInfo("link", "Open")}
        engine.update_baseline("link Open\nlink Open", old_refs)
        identical = engine.compute_diff("link Open\nlink Open", old_refs, max_tokens=0, chars_per_token=4).diff_text
        assert "Unchanged interactive: e1, e2" in identical
        grown = {**old_refs, "e3": FakeRefInfo("link", "Open")}
        result = engine.compute_diff(
            "link Open\nlink Open\nlink Open", grown, max_tokens=0, chars_per_token=4
        ).diff_text
        assert 'New interactive: e3 (link "Open")' in result
        assert "Unchanged interactive: e1, e2" in result

    def test_calculate_fold_threshold_zero_max_tokens(self) -> None:
        engine = SnapshotDiffEngine()
        threshold = engine._calculate_fold_threshold(0, 100)
        assert threshold == 3  # _DIFF_FOLD_THRESHOLD

    def test_calculate_fold_threshold_under_budget(self) -> None:
        engine = SnapshotDiffEngine()
        threshold = engine._calculate_fold_threshold(1000, 500)
        assert threshold == 3

    def test_calculate_fold_threshold_over_budget(self) -> None:
        engine = SnapshotDiffEngine()
        threshold = engine._calculate_fold_threshold(100, 10000)
        assert threshold >= 3
        assert threshold <= 50

    def test_compute_diff_identical_fast_path(self) -> None:
        tree = "\n".join(f'  e{i}: [button] "Action Button {i}"' for i in range(25))
        engine = SnapshotDiffEngine()
        engine.update_baseline(tree, {})
        output = engine.compute_diff(tree, {}, max_tokens=0, chars_per_token=4)
        assert output.is_identical is True
        assert output.additions == 0
        assert output.removals == 0
        assert output.is_fallback_full is False
        assert _IDENTICAL_NOTICE in output.diff_text
        assert "--- Snapshot diff ---" in output.diff_text
        assert output.tokens_saved > 0

    def test_compute_diff_re_created_elements_are_changes_not_identical(self) -> None:
        # A ref is the browser's own handle, so the same element keeps it: a new ref means a new element, and the
        # model must be handed it (here every line changed, so the whole tree is returned).
        baseline_tree = "\n".join(f'  - button "Item {i}" [ref=e{i}]' for i in range(25))
        current_tree = "\n".join(f'  - button "Item {i}" [ref=e{i + 50}]' for i in range(25))
        engine = SnapshotDiffEngine()
        engine.update_baseline(baseline_tree, {})
        output = engine.compute_diff(current_tree, {}, max_tokens=0, chars_per_token=4)
        assert output.is_identical is False
        assert output.is_fallback_full is True
        assert output.diff_text == current_tree

    def test_compute_diff_adaptive_fallback_large_page(self) -> None:
        baseline_lines = [f"line_{i}_content" for i in range(20)]
        baseline_tree = "\n".join(baseline_lines)
        engine = SnapshotDiffEngine()
        engine.update_baseline(baseline_tree, {})

        # Change 15 out of 20 lines (> 60% ratio on >= 10 lines)
        current_lines = [f"completely_different_line_{i}" for i in range(15)] + baseline_lines[15:]
        current_tree = "\n".join(current_lines)

        output = engine.compute_diff(current_tree, {}, max_tokens=0, chars_per_token=4)
        assert output.is_fallback_full is True
        assert output.is_identical is False
        assert output.diff_text == current_tree
        assert output.tokens_saved == 0

    def test_ancestor_container_breadcrumb_preservation(self) -> None:
        lines = [f"header_{i}" for i in range(3)]
        lines.append('  [dialog "User Profile Modal"]')
        lines.extend([f"content_body_{i}" for i in range(15)])
        lines.append("footer")
        baseline_tree = "\n".join(lines)

        engine = SnapshotDiffEngine()
        engine.update_baseline(baseline_tree, {})

        # Modify only the footer
        new_lines = list(lines)
        new_lines[-1] = "footer_updated"
        current_tree = "\n".join(new_lines)

        output = engine.compute_diff(current_tree, {}, max_tokens=0, chars_per_token=4)
        assert output.is_fallback_full is False
        # Ancestor dialog container should be preserved in folded region
        assert '[dialog "User Profile Modal"]' in output.diff_text
        assert "+ footer_updated" in output.diff_text

    def test_snapshot_result_structured_metrics(self) -> None:
        diff_out = DiffOutput(
            diff_text="--- Snapshot diff ---\n+ added line",
            is_identical=False,
            additions=1,
            removals=0,
            unchanged=5,
            is_fallback_full=False,
            tokens_saved=42,
        )
        meta = SnapshotMeta(ref_count=2, estimated_tokens=10)
        result = SnapshotResult(
            aria_tree="sample tree",
            refs=MappingProxyType({}),
            meta=meta,
            is_incremental=True,
            diff_output=diff_out,
        )
        assert result.is_identical is False
        assert result.additions == 1
        assert result.removals == 0
        assert result.tokens_saved == 42
        assert result.is_fallback_full is False

        # Verify tuple unpacking backward compatibility
        tree, meta_dict = result
        assert tree == "sample tree"
        assert meta_dict["ref_count"] == 2
        assert result.tree == "sample tree"

    def test_normalize_line_truncation_and_cache_cap(self) -> None:
        engine = SnapshotDiffEngine()
        # Truncation test
        long_line = "button " + "x" * 600
        norm = engine._normalize_line(long_line)
        assert norm.endswith("...[truncated]")
        assert len(norm) <= 520

        # Cache cap test (simulate filling cache beyond threshold)
        for i in range(2050):
            engine._normalize_line(f"line_{i}")
        assert len(engine._normalization_cache) <= 2048

    def test_diff_text_pure_deletion(self) -> None:
        engine = SnapshotDiffEngine()
        baseline = "\n".join(f"line_{i}" for i in range(15))
        # Keep first 10 lines, remove last 5 (pure deletion)
        current = "\n".join(f"line_{i}" for i in range(10))
        engine.update_baseline(baseline, {})
        output = engine.compute_diff(current, {}, max_tokens=0, chars_per_token=4)
        assert output.removals == 5

    def test_empty_trees_edge_cases(self) -> None:
        """Edge case: empty string trees comparison, whitespace lines and unicode characters."""
        engine = SnapshotDiffEngine()
        engine.update_baseline("", {})
        out = engine.compute_diff("", {}, max_tokens=0, chars_per_token=4)
        assert out.is_identical is True

        # Unicode with special symbols
        unicode_tree_1 = '  e1: [button] "🚀 提交审核 (Submit)"\n  e2: [text] "你好，世界"'
        engine.update_baseline(unicode_tree_1, {})
        unicode_tree_2 = '  e1: [button] "🚀 提交审核 (Submit)"\n  e2: [text] "你好，世界 (已更新)"'
        out2 = engine.compute_diff(unicode_tree_2, {}, max_tokens=0, chars_per_token=4)
        assert out2.is_identical is False
        assert "+ " in out2.diff_text
        assert "已更新" in out2.diff_text

    def test_deeply_nested_containers_breadcrumb_anchor(self) -> None:
        """Edge case: deeply nested ARIA tree with multiple container tags in folded block."""
        engine = SnapshotDiffEngine()
        lines = [
            '  e0: [main "Dashboard"]',
            '    e1: [navigation "Sidebar"]',
            '      e2: [section "Settings"]',
            '        e3: [dialog "Security Preferences"]',
        ]
        # Pad with 25 unchanged items
        lines.extend([f'          e{i + 4}: [button] "Setting Option {i}"' for i in range(25)])
        lines.append('          e99: [button] "Save Changes"')
        engine.update_baseline("\n".join(lines), {})

        # Change only the last item
        new_lines = list(lines)
        new_lines[-1] = '          e99: [button] "Save Changes Immediately"'
        output = engine.compute_diff("\n".join(new_lines), {}, max_tokens=0, chars_per_token=4)
        assert output.is_fallback_full is False
        assert '[dialog "Security Preferences"]' in output.diff_text
        assert "+ " in output.diff_text
        assert "Save Changes Immediately" in output.diff_text
        assert output.additions == 1
        assert output.removals == 1

    def test_lines_that_differ_only_past_the_comparison_limit_read_as_unchanged(self) -> None:
        engine = SnapshotDiffEngine()
        refs = {"e1": FakeRefInfo("button", "Go"), "e2": FakeRefInfo("link", "Home")}
        long_line = '- button "Go" [ref=e1] ' + "x" * 600
        short_line = '- link "Home" [ref=e2]'
        engine.update_baseline(f"{long_line}tail-a\n{short_line}", refs)

        output = engine.compute_diff(f"{long_line}tail-b\n{short_line}", refs, max_tokens=0, chars_per_token=4)

        assert output.is_identical
        assert output.unchanged == 2
        assert output.diff_text.splitlines() == [
            "--- Snapshot diff ---",
            _IDENTICAL_NOTICE,
            "--- Unchanged interactive: e1, e2 ---",
        ]

    def test_an_identical_snapshot_without_refs_lists_no_interactive_elements(self) -> None:
        engine = SnapshotDiffEngine()
        engine.update_baseline("line1\nline2", {})

        output = engine.compute_diff("line1\nline2", {}, max_tokens=0, chars_per_token=4)

        assert output.diff_text.splitlines() == ["--- Snapshot diff ---", _IDENTICAL_NOTICE]

    def test_a_slow_diff_is_logged_with_its_size(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        engine = SnapshotDiffEngine()
        engine.update_baseline("a\nb\nc", {})
        ticks = itertools.count(0.0, 1.0)
        monkeypatch.setattr(snapshot_diff, "time", SimpleNamespace(time=lambda: next(ticks)))

        with caplog.at_level(logging.WARNING, logger=snapshot_diff.logger.name):
            output = engine.compute_diff("a\nX\nc", {}, max_tokens=0, chars_per_token=4)

        assert output.additions == 1
        assert "Diff generation slow: 1000.00ms for 3 lines (+1 -1)" in caplog.text

    def test_a_fast_diff_is_not_logged(self, caplog: pytest.LogCaptureFixture) -> None:
        engine = SnapshotDiffEngine()
        engine.update_baseline("a\nb\nc", {})

        with caplog.at_level(logging.WARNING, logger=snapshot_diff.logger.name):
            engine.compute_diff("a\nX\nc", {}, max_tokens=0, chars_per_token=4)

        assert caplog.records == []
