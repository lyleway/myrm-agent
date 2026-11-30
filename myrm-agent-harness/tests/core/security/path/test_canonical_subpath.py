"""Prefix containment of canonical paths, and the four places that rely on it.

Mirrors `core.security.path.containment`. The consumers are the dangerous-root check and the forbidden, access-root and
workspace zones of `check_path_policy`; each is held to the verdict the resolving boundary check gives.
"""

from __future__ import annotations

import ntpath
import os
import posixpath
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

from myrm_agent_harness.agent.security import checks as checks_module
from myrm_agent_harness.agent.security.checks import check_path_policy
from myrm_agent_harness.agent.security.types import AccessRoot, PathPolicy, PermissionAction
from myrm_agent_harness.core.security.path import containment as containment_module
from myrm_agent_harness.core.security.path import filesystem as filesystem_module
from myrm_agent_harness.core.security.path import is_canonical_subpath, is_dangerous_path, is_within_boundary

POSIX_ONLY = pytest.mark.skipif(os.name == "nt", reason="the spellings and links are POSIX ones")


@pytest.fixture
def posix_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(containment_module, "os", SimpleNamespace(path=posixpath, sep="/"))


@pytest.fixture
def windows_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(containment_module, "os", SimpleNamespace(path=ntpath, sep="\\"))


class TestContract:
    @pytest.mark.parametrize(
        ("child", "parent"),
        [
            ("/ws", "/ws"),
            ("/ws/a", "/ws"),
            ("/ws/a/b/c", "/ws"),
            ("/ws/a", "/ws/"),
            ("/ws", "/ws/"),
            ("/anything", "/"),
            ("/", "/"),
        ],
    )
    def test_the_boundary_and_everything_below_it_is_inside(self, posix_host: None, child: str, parent: str) -> None:
        assert is_canonical_subpath(child, parent) is True

    @pytest.mark.parametrize(
        ("child", "parent"),
        [
            ("/ws2", "/ws"),
            ("/ws2/a", "/ws"),
            ("/ws.bak/a", "/ws"),
            ("/w", "/ws"),
            ("/", "/ws"),
            ("/other/ws", "/ws"),
            ("/WS/a", "/ws"),
        ],
    )
    def test_a_sibling_sharing_a_name_prefix_is_outside_and_so_is_another_spelling_of_the_case(
        self, posix_host: None, child: str, parent: str
    ) -> None:
        assert is_canonical_subpath(child, parent) is False

    @pytest.mark.parametrize(("child", "parent"), [("", "/"), ("/x", ""), ("", "")])
    def test_an_empty_side_is_inside_nothing(self, child: str, parent: str) -> None:
        # The resolving check reads "" as the working directory, so a missing value would pass it.
        assert is_canonical_subpath(child, parent) is False


class TestWindowsSpellings:
    @pytest.mark.parametrize(
        ("child", "parent"),
        [
            ("C:\\foo", "C:\\"),
            ("C:\\", "C:\\"),
            ("C:\\foo", "C:\\foo\\"),
            ("\\\\SERVER\\SHARE\\a", "\\\\server\\share"),
            ("C:\\Users\\x\\.SSH\\k", "c:\\users\\x\\.ssh"),
            ("C:/Users/x/.ssh/k", "C:\\Users\\x\\.ssh"),
        ],
    )
    def test_drive_unc_case_and_separator_spellings_are_inside(
        self, windows_host: None, child: str, parent: str
    ) -> None:
        assert is_canonical_subpath(child, parent) is True

    @pytest.mark.parametrize(
        ("child", "parent"),
        [
            ("C:\\foobar", "C:\\foo"),
            ("D:\\foo", "C:\\"),
            ("\\\\server\\share2\\a", "\\\\server\\share"),
        ],
    )
    def test_another_drive_share_or_name_prefix_is_outside(self, windows_host: None, child: str, parent: str) -> None:
        assert is_canonical_subpath(child, parent) is False


@POSIX_ONLY
def test_every_pair_of_canonical_paths_gets_the_verdict_of_the_resolving_check(tmp_path: Path) -> None:
    folders = ("ws/sub/deep", "ws2/sub", "ws.bak", "w", "outside/inner")
    for folder in folders:
        (tmp_path / folder).mkdir(parents=True)
    try:
        (tmp_path / "ws" / "link_out").symlink_to(tmp_path / "outside")
        (tmp_path / "ws" / "link_in").symlink_to(tmp_path / "ws" / "sub")
        (tmp_path / "ws2" / "link_to_ws").symlink_to(tmp_path / "ws")
    except OSError:
        pytest.skip("symlinks are not available")

    candidates = [
        *(tmp_path / folder for folder in folders),
        *(tmp_path / name for name in ("ws", "ws2", "outside")),
        tmp_path / "ws" / "link_out" / "inner",
        tmp_path / "ws" / "link_in" / "deep",
        tmp_path / "ws2" / "link_to_ws" / "sub",
        tmp_path / "ws" / "missing" / "file.txt",
        tmp_path,
    ]
    canonical = sorted({os.path.realpath(path) for path in candidates} | {"/"})

    pairs = [(child, parent) for child in canonical for parent in canonical]
    disagreements = [(c, p) for c, p in pairs if is_canonical_subpath(c, p) is not is_within_boundary(c, p)]

    assert disagreements == []
    assert any(is_canonical_subpath(c, p) for c, p in pairs if c != p)
    assert not all(is_canonical_subpath(c, p) for c, p in pairs)


@dataclass(frozen=True)
class Zones:
    """A workspace, a forbidden folder and a read-only root, each beside a folder whose name it prefixes."""

    workspace: Path
    workspace_sibling: Path
    forbidden: Path
    forbidden_sibling: Path
    shared: Path
    shared_sibling: Path


@pytest.fixture
def zones(tmp_path: Path) -> Zones:
    names = ("ws", "ws2", "forbidden", "forbidden2", "shared", "shared2")
    for name in names:
        (tmp_path / name).mkdir()
    return Zones(*(Path(os.path.realpath(tmp_path / name)) for name in names))


class TestCheckPathPolicyZones:
    def test_a_forbidden_zone_covers_its_folder_and_not_a_sibling_that_shares_its_name(self, zones: Zones) -> None:
        policy = PathPolicy(forbidden_paths=frozenset({str(zones.forbidden)}))
        workspace = str(zones.workspace)

        inside, reason = check_path_policy(str(zones.forbidden / "a.txt"), policy, workspace)
        sibling, _ = check_path_policy(str(zones.forbidden_sibling / "a.txt"), policy, workspace)

        assert inside is PermissionAction.DENY
        assert "forbidden zone" in reason
        assert sibling is PermissionAction.ASK

    def test_an_access_root_covers_its_folder_and_not_a_sibling_that_shares_its_name(self, zones: Zones) -> None:
        policy = PathPolicy(forbidden_paths=frozenset(), access_roots=(AccessRoot(str(zones.shared), writable=False),))
        workspace = str(zones.workspace)

        inside, _ = check_path_policy(str(zones.shared / "a.txt"), policy, workspace)
        sibling, _ = check_path_policy(str(zones.shared_sibling / "a.txt"), policy, workspace)

        assert inside is PermissionAction.ALLOW
        assert sibling is PermissionAction.ASK

    def test_the_workspace_covers_itself_and_what_is_below_it_and_not_a_sibling_that_shares_its_name(
        self, zones: Zones
    ) -> None:
        policy = PathPolicy(forbidden_paths=frozenset())
        workspace = str(zones.workspace)

        results = {
            "root": check_path_policy(workspace, policy, workspace)[0],
            "below": check_path_policy(str(zones.workspace / "src" / "a.txt"), policy, workspace)[0],
            "sibling": check_path_policy(str(zones.workspace_sibling / "a.txt"), policy, workspace)[0],
        }

        assert results == {
            "root": PermissionAction.ALLOW,
            "below": PermissionAction.ALLOW,
            "sibling": PermissionAction.ASK,
        }

    # 40 below the workspace stays under the 64-segment entry guard (R0) beside any temporary directory's own depth.
    @pytest.mark.parametrize("depth", [1, 8, 40])
    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("notes.txt", PermissionAction.ALLOW),
            (".env", PermissionAction.ASK),
            ("AGENTS.md", PermissionAction.ASK),
        ],
    )
    def test_a_typed_path_gets_the_verdict_the_resolving_check_gives(
        self, zones: Zones, monkeypatch: pytest.MonkeyPatch, depth: int, name: str, expected: PermissionAction
    ) -> None:
        policy = PathPolicy(forbidden_paths=frozenset({str(zones.forbidden)}))
        typed = f"{zones.workspace}{'/a' * depth}/{name}"

        verdict = check_path_policy(typed, policy, str(zones.workspace), require_write=True)
        with monkeypatch.context() as patched:
            patched.setattr(checks_module, "is_canonical_subpath", is_within_boundary)
            resolving = check_path_policy(typed, policy, str(zones.workspace), require_write=True)

        assert verdict[0] is expected
        assert verdict == resolving

    def test_a_zone_check_resolves_nothing_again(self, zones: Zones, monkeypatch: pytest.MonkeyPatch) -> None:
        policy = PathPolicy(
            forbidden_paths=frozenset({str(zones.forbidden)}),
            access_roots=(AccessRoot(str(zones.shared), writable=False),),
        )
        workspace = str(zones.workspace)

        def refuse(self: Path, *args: object, **kwargs: object) -> Path:
            raise AssertionError("a canonical path was resolved again")

        with monkeypatch.context() as patched:
            patched.setattr(Path, "resolve", refuse)
            verdicts = [
                check_path_policy(str(zones.workspace / "a.txt"), policy, workspace)[0],
                check_path_policy(str(zones.shared / "a.txt"), policy, workspace)[0],
                check_path_policy(str(zones.forbidden / "a.txt"), policy, workspace)[0],
            ]

        assert verdicts == [PermissionAction.ALLOW, PermissionAction.ALLOW, PermissionAction.DENY]


class TestDangerousRoots:
    @pytest.fixture
    def home(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        home = tmp_path / "home"
        for folder in (".ssh/keys", ".sshd", ".aws", ".config/gcloud", ".config/other", "proj"):
            (home / folder).mkdir(parents=True)
        monkeypatch.setenv("HOME", str(home))
        roots = {os.path.realpath(home / name) for name in (".ssh", ".aws", ".config", ".config/gcloud")}
        monkeypatch.setattr(filesystem_module, "DANGEROUS_PATHS", frozenset(roots))
        return home

    def test_a_root_covers_its_folder_and_not_a_sibling_that_shares_its_name(self, home: Path) -> None:
        assert is_dangerous_path(str(home / ".ssh" / "keys" / "id_rsa")) is True
        assert is_dangerous_path(str(home / ".ssh")) is True
        assert is_dangerous_path(str(home / ".sshd" / "x")) is False
        assert is_dangerous_path(str(home / "proj" / "x")) is False

    def test_another_spelling_of_the_case_is_dangerous_only_where_the_volume_ignores_case(
        self, home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        spelled = str(home / ".SSH" / "id_rsa")

        monkeypatch.setattr(containment_module, "_FOLDS_CASE", True)
        folded = is_dangerous_path(spelled)
        monkeypatch.setattr(containment_module, "_FOLDS_CASE", False)
        exact = is_dangerous_path(spelled)

        assert (folded, exact) == (True, False)

    @POSIX_ONLY
    def test_a_root_that_became_a_link_after_import_is_followed_at_call_time(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        root = tmp_path / "home" / ".ssh"
        root.parent.mkdir()
        monkeypatch.setattr(filesystem_module, "DANGEROUS_PATHS", frozenset({str(root)}))
        elsewhere = tmp_path / "dotfiles" / "ssh"
        elsewhere.mkdir(parents=True)
        root.symlink_to(elsewhere)

        assert is_dangerous_path(str(root / "id_rsa")) is True
        assert is_dangerous_path(str(elsewhere / "id_rsa")) is True

    def test_the_check_resolves_nothing_again(self, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def refuse(self: Path, *args: object, **kwargs: object) -> Path:
            raise AssertionError("a canonical path was resolved again")

        with monkeypatch.context() as patched:
            patched.setattr(Path, "resolve", refuse)
            verdicts = [is_dangerous_path(str(home / ".aws" / "credentials")), is_dangerous_path(str(home / "proj"))]

        assert verdicts == [True, False]


def _spellings(root: str, home: Path, links: dict[str, str]) -> list[str]:
    """Ways a model can write a path in, beside, above or looping through *root*."""
    parent, name = os.path.split(root)
    typed = [
        root,
        f"{root}/",
        f"{root}//",
        f"{root}/child",
        f"{root}/a/b/c/d",
        f"{root}/./child",
        f"{root}/a/../child",
        f"{parent}/{name}/../{name}/child",
        f"{root}x",
        f"{root}x/child",
        f"{root}2/child",
        f"{root}.bak/child",
        parent,
        f"{parent}/other",
        root.upper(),
        root.lower(),
        f"{root}/child".upper(),
        os.path.relpath(f"{root}/child"),
    ]
    if root.startswith(f"{home}/"):
        typed += [f"~/{os.path.relpath(root, home)}", f"~/{os.path.relpath(root, home)}/child"]
    typed += [f"{link}/child" for link, target in links.items() if target == root]
    return typed


@POSIX_ONLY
@pytest.mark.parametrize("folds_case", [False, True], ids=["case-sensitive-volume", "case-insensitive-volume"])
def test_every_spelling_around_a_dangerous_root_gets_the_verdict_of_the_resolving_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folds_case: bool
) -> None:
    home = Path(os.path.realpath(tmp_path / "home"))
    system = Path(os.path.realpath(tmp_path / "system"))
    root_folders = [home / ".ssh", home / ".aws", home / ".config", home / ".config" / "gcloud"]
    root_folders += [system / "etc", system / "etc" / "nginx", system / "var" / "log", system / "Mixed-Case"]
    for folder in (*root_folders, home / "ws", system / "etcetera"):
        folder.mkdir(parents=True)
    links = {str(home / "ssh_link"): str(home / ".ssh"), str(home / "ws" / "etc_link"): str(system / "etc")}
    try:
        for link, target in links.items():
            os.symlink(target, link)
    except OSError:
        pytest.skip("symlinks are not available")
    roots = frozenset(str(folder) for folder in root_folders)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(filesystem_module, "DANGEROUS_PATHS", roots)
    monkeypatch.setattr(containment_module, "_FOLDS_CASE", folds_case)

    def fold(text: str) -> str:
        return text.casefold() if folds_case else text

    def resolving_verdict(path: str) -> bool:
        normalised = fold(os.path.realpath(os.path.expanduser(path)))
        return any(is_within_boundary(normalised, fold(root)) for root in roots)

    spellings = [spelling for root in sorted(roots) for spelling in _spellings(root, home, links)]
    disagreements = [s for s in spellings if is_dangerous_path(s) is not resolving_verdict(s)]
    dangerous = sum(1 for s in spellings if resolving_verdict(s))

    assert len(spellings) > 150
    assert disagreements == []
    assert 0 < dangerous < len(spellings)
