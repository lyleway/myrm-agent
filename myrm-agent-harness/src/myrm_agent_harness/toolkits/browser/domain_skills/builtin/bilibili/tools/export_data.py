"""Export extracted Bilibili data to Excel or CSV.

[INPUT]
- session: BrowserSession
- args: {"data": str, "filename": str?, "format": "xlsx" | "csv"?}

[OUTPUT]
- JSON summary containing filepath, row_count, file_size_bytes, etc.

[POS]
Bilibili domain skill executable tool.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.browser.domain_skills.social_export import export_records

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.browser.session import BrowserSession


async def export_data(_session: BrowserSession, args: dict[str, str | int]) -> str:
    """Export records to a spreadsheet file.

    The file lands in the server-chosen export directory under a sanitized name, so the only
    decision that matters is whether the agent may write files at all (the file_write permission).
    """
    filename = args.get("filename")
    summary = export_records(
        records=str(args.get("data", "[]")),
        filename=str(filename) if filename is not None else None,
        export_format=str(args.get("format", "xlsx")),
    )
    return json.dumps(summary, ensure_ascii=False, indent=2)
