"""A time read from an ORM row is normalized before it becomes an epoch.

SQLite keeps no offset on a ``DateTime(timezone=True)`` column, so a row read back holds the UTC wall clock that was
written, as a naive ``datetime``. ``.timestamp()`` takes a naive value for host-local time, so on a host that is not on
UTC the epoch is off by the zone's offset (28,800 s on a UTC+8 host). ``as_utc`` pins a naive value to UTC and converts an
aware one to UTC without moving its instant, so wrapping the read is safe on every backend.

The scan flags ``<expr>.<name>_at.timestamp()`` in ``app/``: a call whose receiver is an attribute named ``*_at``. The
one exempt directory is ``channels/providers/``, where the time is an aware object that a third-party SDK hands over,
not a column. A receiver kept in a local variable is not covered: the rule reads names, not types.
"""

from __future__ import annotations

import ast
from pathlib import Path

_APP_ROOT = Path(__file__).resolve().parent.parent.parent / "app"
_EXEMPT_PREFIX = "channels/providers/"


def unnormalized_timestamp_lines(source: str) -> list[int]:
    """Line numbers of ``.timestamp()`` calls whose receiver is an attribute named ``*_at``."""
    return sorted(
        node.lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "timestamp"
        and isinstance(node.func.value, ast.Attribute)
        and node.func.value.attr.endswith("_at")
    )


def unnormalized_sites(root: Path) -> list[str]:
    """``relative/path.py:line`` of every flagged call under ``root``, minus the exempt directory."""
    sites: list[str] = []
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        if relative.startswith(_EXEMPT_PREFIX):
            continue
        source = path.read_text(encoding="utf-8")
        # Parsing every file in app/ takes seconds; only a file that spells the call can contain one.
        if ".timestamp()" in source:
            sites.extend(f"{relative}:{line}" for line in unnormalized_timestamp_lines(source))
    return sites


def test_the_detector_flags_a_time_attribute_read_as_it_is() -> None:
    assert unnormalized_timestamp_lines("row.created_at.timestamp()") == [1]
    assert unnormalized_timestamp_lines("self.row.expires_at.timestamp()") == [1]
    assert unnormalized_timestamp_lines("a = msg.sent_at.timestamp()\nb = row.updated_at.timestamp()") == [1, 2]
    assert unnormalized_timestamp_lines("x = (\n    row.created_at\n    .timestamp()\n)") == [2]


def test_the_detector_lets_a_normalized_or_unrelated_read_through() -> None:
    assert unnormalized_timestamp_lines("as_utc(row.created_at).timestamp()") == []
    assert unnormalized_timestamp_lines("datetime.now(timezone.utc).timestamp()") == []
    assert unnormalized_timestamp_lines("row.created_at.replace(tzinfo=timezone.utc).timestamp()") == []
    assert unnormalized_timestamp_lines("row.created_at.isoformat()") == []
    assert unnormalized_timestamp_lines("row.label.timestamp()") == []
    assert unnormalized_timestamp_lines("time.time()") == []


def test_a_receiver_held_in_a_local_variable_is_outside_the_rule() -> None:
    assert unnormalized_timestamp_lines("created_at.timestamp()") == []


def test_the_exempt_directory_is_skipped_and_the_same_code_elsewhere_is_flagged(tmp_path: Path) -> None:
    flagged = "stamp = raw.created_at.timestamp()\n"
    for relative in ("channels/providers/discord/inbound.py", "channels/routing/plane.py", "api/routes.py"):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(flagged, encoding="utf-8")

    assert unnormalized_sites(tmp_path) == ["api/routes.py:1", "channels/routing/plane.py:1"]


def test_no_time_column_is_read_as_an_epoch_before_it_is_normalized() -> None:
    sites = unnormalized_sites(_APP_ROOT)

    assert sites == [], (
        f"{sites}: a time attribute is turned into an epoch as it is. SQLite returns it naive, UTC wall clock, and "
        "`.timestamp()` reads a naive value as host-local time, so the epoch is off by the host's UTC offset. Wrap the "
        "receiver, `as_utc(row.created_at).timestamp()` (myrm_agent_harness.api); it converts an aware value to UTC without "
        "moving its instant."
    )
