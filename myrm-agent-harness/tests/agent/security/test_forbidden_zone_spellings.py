"""A forbidden folder is forbidden under every spelling the host reads as that folder (PTC repair roadmap D8).

Where the volume ignores case ``~/.SSH`` is ``~/.ssh``, and a name typed with a decomposed accent is the name typed
with the composed one. ``check_path_policy`` used to compare the forbidden zones letter for letter, so those
spellings were only asked about, and a caller that can only be refused (the path gate of a programmatic call) let
them through. The zones that allow, a workspace and an access root, stay exact: a respelling may narrow what runs,
never widen it.
"""

from __future__ import annotations

import os
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from myrm_agent_harness.agent.security.checks import check_path_policy
from myrm_agent_harness.agent.security.types import PathPolicy, PermissionAction
from myrm_agent_harness.core.security.path import containment

FORBIDDEN = "vault\u00e9"

ASK = PermissionAction.ASK
DENY = PermissionAction.DENY
ALLOW = PermissionAction.ALLOW


def _decomposed(text: str) -> str:
    return unicodedata.normalize("NFD", text)


SPELLINGS: dict[str, Callable[[str], str]] = {
    "upper": str.upper,
    "decomposed": _decomposed,
    "upper-decomposed": lambda text: _decomposed(text.upper()),
}


@dataclass(frozen=True)
class Zones:
    workspace: Path
    forbidden: Path
    forbidden_sibling: Path
    unrelated: Path

    def spelled(self, folder: Path, how: Callable[[str], str], leaf: str | None = None) -> str:
        """``folder`` with its own name, and ``leaf`` below it, respelled by ``how``."""
        text = f"{folder.parent}/{how(folder.name)}"
        return text if leaf is None else f"{text}/{how(leaf)}"


@pytest.fixture
def zones(tmp_path: Path) -> Zones:
    names = ("ws", FORBIDDEN, f"{FORBIDDEN}2", "other")
    for name in names:
        (tmp_path / name).mkdir()
    return Zones(*(Path(os.path.realpath(tmp_path / name)) for name in names))


def _verdict(typed: str, zones: Zones, forbidden: str | None = None) -> PermissionAction:
    policy = PathPolicy(forbidden_paths=frozenset({forbidden or str(zones.forbidden)}))
    return check_path_policy(typed, policy, str(zones.workspace))[0]


@pytest.mark.parametrize("folds_case", [True, False], ids=["case-insensitive-volume", "case-sensitive-volume"])
class TestOnAHostThatIgnoresCase:
    @pytest.fixture(autouse=True)
    def _volume(self, monkeypatch: pytest.MonkeyPatch, folds_case: bool) -> None:
        monkeypatch.setattr(containment, "_FOLDS_CASE", folds_case)

    @pytest.mark.parametrize("how", SPELLINGS.values(), ids=SPELLINGS.keys())
    def test_a_file_below_a_forbidden_folder_is_denied_in_every_spelling(
        self, zones: Zones, folds_case: bool, how: Callable[[str], str]
    ) -> None:
        typed = zones.spelled(zones.forbidden, how, "a.txt")

        assert _verdict(typed, zones) == (DENY if folds_case else ASK)

    @pytest.mark.parametrize("how", SPELLINGS.values(), ids=SPELLINGS.keys())
    def test_the_forbidden_folder_itself_is_denied_in_every_spelling(
        self, zones: Zones, folds_case: bool, how: Callable[[str], str]
    ) -> None:
        assert _verdict(zones.spelled(zones.forbidden, how), zones) == (DENY if folds_case else ASK)

    @pytest.mark.parametrize("how", SPELLINGS.values(), ids=SPELLINGS.keys())
    def test_a_folder_configured_in_another_spelling_covers_the_folder(
        self, zones: Zones, folds_case: bool, how: Callable[[str], str]
    ) -> None:
        configured = zones.spelled(zones.forbidden, how)

        assert _verdict(str(zones.forbidden / "a.txt"), zones, configured) == (DENY if folds_case else ASK)

    @pytest.mark.parametrize("how", SPELLINGS.values(), ids=SPELLINGS.keys())
    def test_a_sibling_that_shares_the_name_and_an_unrelated_folder_are_still_asked(
        self, zones: Zones, folds_case: bool, how: Callable[[str], str]
    ) -> None:
        sibling = zones.spelled(zones.forbidden_sibling, how, "a.txt")
        unrelated = zones.spelled(zones.unrelated, how, "a.txt")

        assert [_verdict(sibling, zones), _verdict(unrelated, zones)] == [ASK, ASK]

    def test_the_spelling_it_was_written_in_keeps_its_verdict(self, zones: Zones, folds_case: bool) -> None:
        assert _verdict(str(zones.forbidden / "a.txt"), zones) == DENY
        assert _verdict(str(zones.forbidden_sibling / "a.txt"), zones) == ASK

    def test_the_workspace_that_allows_stays_exact(self, zones: Zones, folds_case: bool) -> None:
        policy = PathPolicy(forbidden_paths=frozenset())
        workspace = str(zones.workspace)

        exact = check_path_policy(f"{workspace}/a.txt", policy, workspace)[0]
        respelled = check_path_policy(f"{zones.workspace.parent}/WS/a.txt", policy, workspace)[0]

        assert (exact, respelled) == (ALLOW, ASK)
