"""Wiki in-place writes encode UTF-8 in memory before touching disk."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.wiki.core.claims_contract.lineage import write_wiki_metadata_merge
from myrm_agent_harness.toolkits.wiki.core.frontmatter_contract import repair_file_frontmatter
from myrm_agent_harness.toolkits.wiki.core.refactor import _inject_rename_metadata
from myrm_agent_harness.toolkits.wiki.pipeline.cognitive_map.atomic_io import atomic_write_text

_WIKI_SRC_ROOT = Path(__file__).resolve().parents[3] / "src" / "myrm_agent_harness" / "toolkits" / "wiki"
_WRITE_TEXT_CALL = re.compile(r"\.write_text\s*\(")


def test_wiki_source_uses_atomic_write_instead_of_write_text() -> None:
    """Ratchet: no wiki module writes in place with ``Path.write_text``."""
    offenders: list[str] = []
    for path in sorted(_WIKI_SRC_ROOT.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if _WRITE_TEXT_CALL.search(line):
                offenders.append(f"{path.relative_to(_WIKI_SRC_ROOT)}:{lineno}: {line.strip()}")
    assert offenders == []


def test_metadata_merge_uses_atomic_write_and_sidecar_state_preserves_bytes_on_surrogate_error(
    tmp_path: Path,
) -> None:
    target = tmp_path / "metadata.json"
    original = b'{"existing": "ok"}'
    target.write_bytes(original)

    from myrm_agent_harness.toolkits.wiki.pipeline.sidecar import WikiDirectorySidecarBuilder

    # sidecar._write_state uses ensure_ascii=False, so a lone surrogate raises UnicodeEncodeError.
    state_path = tmp_path / "sidecar_state.json"
    state_original = b'{"updated_at": "ok"}'
    state_path.write_bytes(state_original)
    generator = object.__new__(WikiDirectorySidecarBuilder)
    generator._state_path = state_path
    with pytest.raises(UnicodeEncodeError):
        generator._write_state({"bad\ud800dir": "sig"})

    assert state_path.read_bytes() == state_original
    assert sorted(p.name for p in tmp_path.iterdir()) == ["metadata.json", "sidecar_state.json"]

    # write_wiki_metadata_merge routes through atomic_write (temp file + replace, never truncating target).
    with pytest.MonkeyPatch.context() as mp:
        called: list[Path] = []
        from myrm_agent_harness.infra.atomic_write import atomic_write as real_atomic_write
        from myrm_agent_harness.toolkits.wiki.core.claims_contract import lineage as lineage_mod

        def spy_atomic_write(path: str | Path, content: str | bytes, *, mode: int | None = 0o600) -> None:
            called.append(Path(path))
            real_atomic_write(path, content, mode=mode)

        mp.setattr(lineage_mod, "atomic_write", spy_atomic_write)
        write_wiki_metadata_merge(target, {"updated": True})
    assert called == [target]


def test_atomic_write_text_preserves_existing_file_on_surrogate_error(tmp_path: Path) -> None:
    target = tmp_path / "index.md"
    original = b"# Index\n\nImportant entry\n"
    target.write_bytes(original)

    with pytest.raises(UnicodeEncodeError):
        atomic_write_text(target, "bad \ud800 content")

    assert target.read_bytes() == original
    assert list(tmp_path.iterdir()) == [target]


def test_repair_file_frontmatter_preserves_existing_file_on_surrogate_error(tmp_path: Path) -> None:
    target = tmp_path / "note.md"
    original = "# Precious Note\n\nLine with bad \ud800 surrogate.\n"
    # Simulate a file that already holds surrogate-escaped bytes or a mocked reader returning a lone surrogate.
    target.write_bytes(b"# Precious Note\n\nKeep these bytes intact.\n")
    original_bytes = target.read_bytes()

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "read_text", lambda self, *_a, **_kw: original if self == target else "")
        with pytest.raises(UnicodeEncodeError):
            repair_file_frontmatter(target, is_raw_import=False)

    assert target.read_bytes() == original_bytes
    assert list(tmp_path.iterdir()) == [target]


def test_inject_rename_metadata_preserves_existing_file_on_surrogate_error(tmp_path: Path) -> None:
    target = tmp_path / "renamed.md"
    original_bytes = b"---\ntitle: Safe\n---\nBody stays intact.\n"
    target.write_bytes(original_bytes)

    changed = _inject_rename_metadata(target, "bad\ud800slug")

    assert changed is False
    assert target.read_bytes() == original_bytes
    assert list(tmp_path.iterdir()) == [target]
