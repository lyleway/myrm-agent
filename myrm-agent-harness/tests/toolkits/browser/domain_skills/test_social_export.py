"""Export files: each export claims a new name, and the name stays a plain stem inside the export directory."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.browser.domain_skills import social_export

_RECORDS: list[dict[str, str | int]] = [{"title": "a", "play": 1}, {"title": "b", "play": 2}]


@pytest.fixture
def export_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    target = tmp_path / "exports"
    target.mkdir()
    monkeypatch.setattr(social_export, "_resolve_export_dir", lambda: target)
    return target


def _csv_rows(filepath: str) -> list[dict[str, str]]:
    with Path(filepath).open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def test_repeated_name_gets_a_numeric_suffix_and_keeps_the_first_file(export_dir: Path) -> None:
    first = social_export.export_records(_RECORDS, filename="feed", export_format="csv")
    second = social_export.export_records(_RECORDS[:1], filename="feed", export_format="csv")

    assert (first["filename"], second["filename"]) == ("feed.csv", "feed_1.csv")
    assert len(_csv_rows(first["filepath"])) == 2
    assert len(_csv_rows(second["filepath"])) == 1
    assert sorted(p.name for p in export_dir.iterdir()) == ["feed.csv", "feed_1.csv"]


def test_name_is_reduced_to_a_stem_inside_the_export_directory(export_dir: Path) -> None:
    result = social_export.export_records(_RECORDS, filename="../../etc/report.xlsx", export_format="csv")

    assert result["filename"] == "....etcreport.csv"
    assert Path(result["filepath"]).parent == export_dir


def test_csv_keeps_every_column_and_value(export_dir: Path) -> None:
    result = social_export.export_records(_RECORDS, filename="feed", export_format="csv")

    assert _csv_rows(result["filepath"]) == [{"title": "a", "play": "1"}, {"title": "b", "play": "2"}]


def test_xlsx_export_writes_a_header_and_rows(export_dir: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    result = social_export.export_records(_RECORDS, filename="feed")

    sheet = openpyxl.load_workbook(result["filepath"]).worksheets[0]
    assert result["format"] == "xlsx"
    assert [row[0].value for row in sheet.iter_rows()] == ["title", "a", "b"]
