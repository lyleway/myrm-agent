"""A Linux password entry is a secure input the snapshot registers: it takes a fill, and its value is never read.

Covers:
- AT-SPI names a password entry "password text" (at-spi2-core atspi/atspi-misc.c, and atspi_accessible_get_role_name
  returns that untranslated name), so the snapshot lists it as an element that takes fill
- the role is one is_secure_role recognises, so a credential fill may target it and no capture carries its value
- a fill of that element reaches its editable text interface, and the snapshot's role and name still identify it
"""

from __future__ import annotations

import sys
from unittest.mock import MagicMock

import pytest

from myrm_agent_harness.toolkits.computer_use.dref.types import is_secure_role
from myrm_agent_harness.toolkits.computer_use.perception import linux_ax

_PASSWORD_ROLE = "password text"


def _password_entry(name: str) -> MagicMock:
    entry = MagicMock()
    entry.getRoleName.return_value = _PASSWORD_ROLE
    entry.name = name
    entry.getState.return_value = MagicMock()
    entry.childCount = 0
    entry.queryComponent.return_value.getExtents.return_value = MagicMock(x=1, y=2, width=200, height=30)
    return entry


def _login_window(*children: MagicMock) -> MagicMock:
    app = MagicMock()
    app.getRoleName.return_value = "application"
    app.name = "Login"
    app.getState.return_value = MagicMock()
    app.childCount = len(children)
    app.getChildAtIndex.side_effect = lambda index: children[index]
    app.get_process_id.return_value = 42
    return app


def _desktop_of(monkeypatch: pytest.MonkeyPatch, *apps: MagicMock) -> None:
    desktop = MagicMock()
    desktop.childCount = len(apps)
    desktop.getChildAtIndex.side_effect = lambda index: apps[index]
    pyatspi = MagicMock()
    pyatspi.Registry.getDesktop.return_value = desktop
    monkeypatch.setitem(sys.modules, "pyatspi", pyatspi)


def test_a_password_entry_is_registered_as_a_secure_element_that_takes_fill(monkeypatch: pytest.MonkeyPatch) -> None:
    _desktop_of(monkeypatch, _login_window(_password_entry("Password")))

    snapshot = linux_ax._try_pyatspi_snapshot(target_app="Login")

    assert snapshot is not None
    (ref,) = snapshot.refs.values()
    assert (ref.role, ref.name, ref.actions) == (_PASSWORD_ROLE, "Password", ("click", "fill"))
    assert is_secure_role(ref.role)


def test_a_fill_reaches_the_editable_text_of_the_password_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    entry = _password_entry("Password")
    _desktop_of(monkeypatch, _login_window(entry))

    result = linux_ax.invoke_ax_element("login@42:0", "fill", "s3cret", role=_PASSWORD_ROLE, name="Password")

    assert result.success is True
    entry.queryEditableText.return_value.setTextContents.assert_called_once_with("s3cret")
