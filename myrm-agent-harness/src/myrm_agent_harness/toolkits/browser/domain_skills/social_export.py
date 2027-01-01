"""Social data export utility for domain skills.

Exports extracted social media feeds, notes, and comments to Excel (.xlsx) or UTF-8-SIG CSV.

[INPUT]
- records: Sequence[dict[str, Any]] | str (JSON-encoded array of records)
- filename: Optional[str]
- format: "xlsx" | "csv" (default: "xlsx")
- infra.data_dir::resolve_data_dir (POS: Single entry point for the Myrm state root; harness and server code derive every state path from it)

[OUTPUT]
- dict containing status, filepath, row_count, columns, file_size_bytes

[POS]
Domain skill executable layer helper. Pure Python + openpyxl (with CSV fallback).
"""

from __future__ import annotations

import csv
import json
import logging
import os
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from myrm_agent_harness.infra.data_dir import resolve_data_dir

logger = logging.getLogger(__name__)


def _resolve_export_dir() -> Path:
    """Return the server-chosen export directory; the agent never picks where files land."""
    if os.path.exists("/workspace"):
        p = Path("/workspace/exports")
    else:
        p = resolve_data_dir() / "exports"

    p.mkdir(parents=True, exist_ok=True)
    return p


_EXPORT_EXTENSIONS = (".xlsx", ".csv")


def _sanitize_stem(name: str) -> str:
    """Reduce a model-supplied name to a plain file stem; the writer appends the extension."""
    clean = "".join(c for c in name if c.isalnum() or c in ("-", "_", ".")).strip()
    for ext in _EXPORT_EXTENSIONS:
        if clean.lower().endswith(ext):
            clean = clean[: -len(ext)]
    return clean or f"social_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}"


def _claim_export_path(export_dir: Path, stem: str, ext: str) -> Path:
    """Create a new empty file for this export and return it.

    Exclusive creation claims the name atomically, so a later export with the same stem gets a numeric
    suffix rather than replacing the earlier file.
    """
    index = 0
    while True:
        path = export_dir / (f"{stem}.{ext}" if index == 0 else f"{stem}_{index}.{ext}")
        try:
            with path.open("x"):
                return path
        except FileExistsError:
            index += 1


def export_records(
    records: Sequence[dict[str, Any]] | str,
    *,
    filename: str | None = None,
    export_format: str = "xlsx",
) -> dict[str, Any]:
    """Export list of dictionaries to Excel (.xlsx) or CSV.

    Args:
        records: List of dictionaries or JSON string.
        filename: Optional target file name.
        export_format: "xlsx" or "csv".

    Returns:
        Summary dict with filepath, row_count, file_size_bytes, etc.
    """
    if isinstance(records, str):
        try:
            parsed = json.loads(records)
            if isinstance(parsed, list):
                records = parsed
            elif isinstance(parsed, dict):
                records = [parsed]
            else:
                records = []
        except Exception:
            records = []

    normalized_records: list[dict[str, Any]] = [r for r in records if isinstance(r, dict)]
    export_dir = _resolve_export_dir()
    fmt = export_format.lower().strip()
    if fmt not in ("xlsx", "csv"):
        fmt = "xlsx"

    # Collect unified fieldnames preserving insertion order
    fieldnames: list[str] = []
    seen_fields: set[str] = set()
    for row in normalized_records:
        for k in row:
            if k not in seen_fields:
                seen_fields.add(k)
                fieldnames.append(k)

    if not fieldnames:
        fieldnames = ["message"]
        if not normalized_records:
            normalized_records = [{"message": "No records extracted"}]

    stem = _sanitize_stem(filename or f"export_{datetime.now().strftime('%Y%m%d_%H%M%S')}")

    # Try Excel export first if requested
    if fmt == "xlsx":
        try:
            import openpyxl
            from openpyxl.styles import Alignment, Font, PatternFill
            from openpyxl.worksheet.worksheet import Worksheet

            wb = openpyxl.Workbook()
            ws = wb.active
            if not isinstance(ws, Worksheet):
                raise RuntimeError("openpyxl Workbook() returned no worksheet")
            ws.title = "Social Data"

            # Header row
            header_font = Font(name="Arial", size=11, bold=True, color="FFFFFF")
            header_fill = PatternFill(start_color="336699", end_color="336699", fill_type="solid")
            header_align = Alignment(horizontal="center", vertical="center", wrap_text=True)

            ws.append(fieldnames)
            for col_idx in range(1, len(fieldnames) + 1):
                cell = ws.cell(row=1, column=col_idx)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = header_align

            # Data rows
            for row in normalized_records:
                row_vals = []
                for k in fieldnames:
                    val = row.get(k, "")
                    if isinstance(val, (dict, list)):
                        row_vals.append(json.dumps(val, ensure_ascii=False))
                    else:
                        row_vals.append(str(val) if val is not None else "")
                ws.append(row_vals)

            # Auto-adjust column width
            for col in ws.columns:
                max_len = 0
                col_letter = openpyxl.utils.get_column_letter(col[0].column)
                for cell in col:
                    val_str = str(cell.value or "")
                    # Treat CJK characters as length 2 for width calculation
                    cjk_count = sum(1 for ch in val_str if ord(ch) > 127)
                    cell_len = len(val_str) + cjk_count
                    if cell_len > max_len:
                        max_len = cell_len
                ws.column_dimensions[col_letter].width = min(max(max_len + 3, 10), 60)

            target_path = _claim_export_path(export_dir, stem, "xlsx")
            wb.save(target_path)
            return {
                "status": "success",
                "filepath": str(target_path.resolve()),
                "filename": target_path.name,
                "format": "xlsx",
                "row_count": len(normalized_records),
                "columns": fieldnames,
                "file_size_bytes": target_path.stat().st_size,
            }
        except ImportError:
            logger.warning("openpyxl not available, falling back to UTF-8-SIG CSV export.")

    # CSV export with UTF-8 BOM
    target_path = _claim_export_path(export_dir, stem, "csv")
    with open(target_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in normalized_records:
            clean_row = {}
            for k in fieldnames:
                val = row.get(k, "")
                if isinstance(val, (dict, list)):
                    clean_row[k] = json.dumps(val, ensure_ascii=False)
                else:
                    clean_row[k] = str(val) if val is not None else ""
            writer.writerow(clean_row)

    return {
        "status": "success",
        "filepath": str(target_path.resolve()),
        "filename": target_path.name,
        "format": "csv",
        "row_count": len(normalized_records),
        "columns": fieldnames,
        "file_size_bytes": target_path.stat().st_size,
    }
