"""Normalize heterogeneous LLM file_edit_tool payloads into edits[].

[INPUT]
- (none — pure dict parsing)

[OUTPUT]
- normalize_edits_payload: Coerce flat or JSON-string edits into edits[]
- FLAT_EDIT_KEYS: Every spelling of an edit's two texts the normalizer reads
- merge_edits_for_diff: Combined old/new strings for UI diff preview

[POS]
LLM input normalizer for file_edit_tool. Accepts legacy flat old_str/new_str without exposing them in schema.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

# The spellings of an edit's two texts, the schema's own first.
_OLD_KEYS = ("old_str", "old_string")
_NEW_KEYS = ("new_str", "new_string")
FLAT_EDIT_KEYS: frozenset[str] = frozenset((*_OLD_KEYS, *_NEW_KEYS))


def _first_present(raw: Mapping[str, object], keys: tuple[str, ...]) -> object | None:
    """The value of the first of `keys` that `raw` carries with a value."""
    return next((value for key in keys if (value := raw.get(key)) is not None), None)


def _coerce_edit_item(raw: object) -> dict[str, str]:
    if isinstance(raw, Mapping):
        old = _first_present(raw, _OLD_KEYS)
        new = _first_present(raw, _NEW_KEYS)
        if old is None:
            raise ValueError("Each edit requires old_str")
        return {"old_str": str(old), "new_str": "" if new is None else str(new)}
    raise ValueError("Each edit must be an object with old_str and new_str")


def normalize_edits_payload(data: Mapping[str, object]) -> list[dict[str, str]]:
    """Return normalized edits list from raw tool args (supports legacy flat fields)."""
    if "edits" in data and data["edits"] is not None:
        edits_raw = data["edits"]
        if isinstance(edits_raw, str):
            parsed = json.loads(edits_raw)
            if not isinstance(parsed, list):
                raise ValueError("edits JSON string must decode to an array")
            edits_raw = parsed
        if not isinstance(edits_raw, Sequence) or isinstance(edits_raw, (str, bytes)):
            raise ValueError("edits must be an array")
        return [_coerce_edit_item(item) for item in edits_raw]

    old = _first_present(data, _OLD_KEYS)
    if old is None:
        raise ValueError("file_edit_tool requires edits[] or old_str/new_str")

    new = _first_present(data, _NEW_KEYS)
    return [{"old_str": str(old), "new_str": "" if new is None else str(new)}]


def merge_edits_for_diff(edits: Sequence[Mapping[str, str]]) -> tuple[str, str]:
    """Build combined old/new strings for UI diff preview."""
    if not edits:
        return "", ""
    if len(edits) == 1:
        item = edits[0]
        return str(item.get("old_str", "")), str(item.get("new_str", ""))
    old_parts: list[str] = []
    new_parts: list[str] = []
    for index, item in enumerate(edits, start=1):
        old_parts.append(f"--- edit {index} ---\n{item.get('old_str', '')}")
        new_parts.append(f"--- edit {index} ---\n{item.get('new_str', '')}")
    return "\n".join(old_parts), "\n".join(new_parts)


__all__ = ["FLAT_EDIT_KEYS", "merge_edits_for_diff", "normalize_edits_payload"]
