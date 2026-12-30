"""The packages a test run imports are the ones of its own checkout.

[INPUT]
- tests/support/checkout_imports.py::assert_imported_from (POS: the check conftest runs before any test module)

[OUTPUT]
- that an entry already listed further back is moved to the front once, that the packages of this checkout resolve inside
  it, that a package resolved from another checkout or not installed at all fails naming the package and the checkout,
  and that a root missing on disk is not checked

[POS]
A copy of the server or the harness from another checkout would make every result describe that copy. The session-level
call in conftest fails the run on it; these cases show the check tells the two apart, so a passing run means the check ran.
"""

from __future__ import annotations

import sys
from importlib.machinery import ModuleSpec
from pathlib import Path

import pytest

from tests.support import checkout_imports
from tests.support.checkout_imports import assert_imported_from, put_first_on_path

_SERVER_ROOT = Path(__file__).resolve().parents[2]
_HARNESS_SRC = _SERVER_ROOT.parent / "myrm-agent-harness" / "src"


def test_an_entry_already_listed_further_back_is_moved_to_the_front_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "path", ["/stale", "/other", "/checkout/src", "/tail"])

    put_first_on_path("/checkout/src")

    assert sys.path == ["/checkout/src", "/stale", "/other", "/tail"]


def test_the_packages_of_this_checkout_resolve_inside_it() -> None:
    assert_imported_from({"app": _SERVER_ROOT, "myrm_agent_harness": _HARNESS_SRC})


def test_a_package_resolved_from_another_checkout_fails_naming_both_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    this_checkout = tmp_path / "this-checkout"
    this_checkout.mkdir()
    foreign = tmp_path / "other-checkout" / "app" / "__init__.py"
    monkeypatch.setattr(checkout_imports, "find_spec", lambda name: ModuleSpec(name, None, origin=str(foreign)))

    with pytest.raises(RuntimeError, match="app would be imported from") as raised:
        assert_imported_from({"app": this_checkout})
    assert str(this_checkout) in str(raised.value)


def test_a_package_that_resolves_to_nothing_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    this_checkout = tmp_path / "this-checkout"
    this_checkout.mkdir()
    monkeypatch.setattr(checkout_imports, "find_spec", lambda name: None)

    with pytest.raises(RuntimeError, match="app would be imported from None"):
        assert_imported_from({"app": this_checkout})


def test_a_root_missing_on_disk_is_not_checked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(checkout_imports, "find_spec", lambda name: None)

    assert_imported_from({"myrm_agent_harness": tmp_path / "no-such-checkout"})
