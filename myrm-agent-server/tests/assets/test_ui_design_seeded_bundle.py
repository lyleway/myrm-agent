"""The ui-design checker runs from the copy the seed sync writes for a user, not only from the source tree.

The command imports its sibling module ``design_rules``, so a change to the seed sync's rules, or to a file's name, that
drops one of the two files would hand a user a command that fails on import, and no test of the source tree would notice.
This test syncs the real prebuilt seeds into a temporary storage, checks that both files arrive unchanged, and runs the
synced command on a page.

[INPUT]
- assets/prebuilt_skills/ui-design: the bundle that is synced and run
- app/core/skills/prebuilt_sync.py: the seed sync under test
- tests/support/ui_design_skill_script.py: where the source bundle is

[OUTPUT]
- Fails when the synced bundle lacks one of the two scripts or differs from the source, or when the synced command
  cannot check a page

[POS]
Packaging test of the prebuilt skill script, next to ``test_ui_design_cli.py``, which runs the source tree's copy.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from myrm_agent_harness.toolkits.storage.local import LocalStorageBackend

from app.core.skills import prebuilt_sync
from app.core.storage.paths import get_skill_file_path
from app.core.storage.types import SkillType
from tests.support.ui_design_skill_script import SKILL_DIR

_SKILL_ID = "ui-design"
_BUNDLE = ("scripts/check_ui_design.py", "scripts/design_rules.py")


@pytest.fixture
async def seeded_skill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The directory the seed sync writes the skill to; the sync runs once per process unless this flag is cleared."""
    monkeypatch.setattr(prebuilt_sync, "_synced", False)
    storage = LocalStorageBackend(str(tmp_path / "storage"))
    result = await prebuilt_sync.sync_prebuilt_seeds(storage)
    assert _SKILL_ID in result.skill_ids
    return (storage.base_path / get_skill_file_path(SkillType.PREBUILT, _SKILL_ID, _BUNDLE[0])).parents[1]


@pytest.mark.parametrize("relative", _BUNDLE)
def test_the_synced_skill_holds_both_scripts_unchanged(seeded_skill: Path, relative: str) -> None:
    assert (seeded_skill / relative).read_bytes() == (SKILL_DIR / relative).read_bytes()


def test_the_synced_command_checks_a_page(tmp_path: Path, seeded_skill: Path) -> None:
    page = tmp_path / "index.html"
    page.write_text("<style>body{font-family:Inter,sans-serif}.x{animation:a 1s}</style><button>Go</button>\n", encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(seeded_skill / _BUNDLE[0]), str(page)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "[floor/reduced-motion]" in result.stdout
    assert "[finish/default-font]" in result.stdout
