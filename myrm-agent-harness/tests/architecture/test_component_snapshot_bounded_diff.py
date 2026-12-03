"""Architecture gate: component snapshots bounded diff validation.

Asserts that tool layers, middleware stack, context strategies, and system defaults
do not experience silent behavioral or schema drift from canonical baseline snapshots.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_REPO_ROOT))
sys.path.insert(0, str(_REPO_ROOT / "src"))

from harness_packaging.component_snapshots import (
    compute_bounded_diff,
    export_all_snapshots,
    get_snapshots_dir,
    save_snapshots_to_disk,
)


@pytest.mark.architecture
def test_component_snapshots_exist() -> None:
    """Verify that all 4 canonical component snapshots exist on disk."""
    snapshots_dir = get_snapshots_dir()
    assert snapshots_dir.is_dir(), f"Missing snapshots directory: {snapshots_dir}"

    expected_files = [
        "tool_surface_snapshot.json",
        "middleware_stack_snapshot.json",
        "context_strategies_snapshot.json",
        "system_defaults_snapshot.json",
    ]
    for filename in expected_files:
        snapshot_file = snapshots_dir / filename
        assert snapshot_file.is_file(), f"Missing component snapshot file: {snapshot_file}"


@pytest.mark.architecture
def test_component_snapshots_bounded_diff_clean() -> None:
    """Assert zero bounded diff between live harness component exports and baseline snapshots."""
    snapshots_dir = get_snapshots_dir()
    baseline_data: dict[str, object] = {}

    for key in (
        "tool_surface",
        "middleware_stack",
        "context_strategies",
        "system_defaults",
    ):
        file_path = snapshots_dir / f"{key}_snapshot.json"
        baseline_data[key] = json.loads(file_path.read_text(encoding="utf-8"))

    current_data = export_all_snapshots()
    diffs = compute_bounded_diff(current_data, baseline_data)

    if diffs:
        diff_report = "\n  - ".join(diffs)
        pytest.fail(
            f"Component snapshot bounded diff detected (silent architectural drift):\n  - {diff_report}\n\n"
            f"If this change is intentional, update baseline via: "
            f"`python myrm-agent-harness/scripts/update_component_snapshots.py`"
        )


@pytest.mark.architecture
def test_compute_bounded_diff_detects_layer_and_config_mismatch() -> None:
    """Assert compute_bounded_diff captures synthetic tool layer and system default diffs."""
    mock_base = {
        "tool_surface": [{"name": "mock_tool", "layer": "CORE", "layer_value": 10}],
        "middleware_stack": [{"symbol": "mock_mw", "present": True, "type": "function"}],
        "context_strategies": [{"strategy": "summary", "symbol": "mock_sym", "present": True}],
        "system_defaults": {"k1": "v1"},
    }
    mock_curr = {
        "tool_surface": [
            {"name": "mock_tool", "layer": "HIGH_PRIORITY", "layer_value": 20},
            {"name": "new_tool", "layer": "CORE", "layer_value": 10},
        ],
        "middleware_stack": [{"symbol": "mock_mw", "present": True, "type": "function"}],
        "context_strategies": [{"strategy": "summary", "symbol": "mock_sym", "present": True}],
        "system_defaults": {"k1": "v2"},
    }
    diffs = compute_bounded_diff(mock_curr, mock_base)
    assert len(diffs) >= 3
    diff_text = " ".join(diffs)
    assert "Added tools" in diff_text
    assert "Layer mismatch" in diff_text
    assert "Configuration mismatch" in diff_text


def _export(**sections: object) -> dict[str, object]:
    """Build an export in the shape of export_all_snapshots, overriding only the given sections."""
    export: dict[str, object] = {
        "tool_surface": [],
        "middleware_stack": [],
        "context_strategies": [],
        "system_defaults": {},
    }
    export.update(sections)
    return export


@pytest.mark.architecture
def test_compute_bounded_diff_detects_removed_tools() -> None:
    """A tool that disappears from the live surface is reported by name."""
    kept = {"name": "kept_tool", "layer": "CORE", "layer_value": 10}
    gone = {"name": "gone_tool", "layer": "CORE", "layer_value": 10}

    diffs = compute_bounded_diff(_export(tool_surface=[kept]), _export(tool_surface=[kept, gone]))

    assert diffs == ["Tool Surface: Removed tools: ['gone_tool']"]


@pytest.mark.architecture
@pytest.mark.parametrize(
    ("section", "label"),
    [
        ("middleware_stack", "Middleware Stack"),
        ("context_strategies", "Context Strategies"),
    ],
)
def test_compute_bounded_diff_detects_symbol_set_changes(section: str, label: str) -> None:
    """A symbol added or dropped in a symbol-keyed section is reported once, naming only the changed symbols."""
    baseline = _export(**{section: [{"symbol": "kept_symbol"}, {"symbol": "dropped_symbol"}]})
    current = _export(**{section: [{"symbol": "kept_symbol"}, {"symbol": "added_symbol"}]})

    diffs = compute_bounded_diff(current, baseline)

    assert len(diffs) == 1
    assert diffs[0].startswith(f"{label}: Symbol set changed")
    assert "dropped_symbol" in diffs[0]
    assert "added_symbol" in diffs[0]
    assert "kept_symbol" not in diffs[0]


@pytest.mark.architecture
def test_save_snapshots_to_disk_writes_canonical_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The updater writes one key-sorted, indented, newline-terminated, non-ASCII-preserving file per snapshot."""
    payload = {
        "tool_surface": [],
        "middleware_stack": [],
        "context_strategies": [],
        "system_defaults": {"zeta": 1, "alpha": "é"},
    }
    monkeypatch.setattr("harness_packaging.component_snapshots.export_all_snapshots", lambda: payload)
    target = tmp_path / "nested" / "snapshots"

    save_snapshots_to_disk(target)

    assert sorted(path.name for path in target.iterdir()) == [
        "context_strategies_snapshot.json",
        "middleware_stack_snapshot.json",
        "system_defaults_snapshot.json",
        "tool_surface_snapshot.json",
    ]
    assert (target / "system_defaults_snapshot.json").read_text(encoding="utf-8") == (
        '{\n  "alpha": "é",\n  "zeta": 1\n}\n'
    )
    assert (target / "tool_surface_snapshot.json").read_text(encoding="utf-8") == "[]\n"
