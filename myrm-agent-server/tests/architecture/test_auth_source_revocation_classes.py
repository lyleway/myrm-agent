"""Every ``auth_source`` the app can hand out is sorted into a revocation class, or listed as out of reach on purpose.

[INPUT]
- app/**/*.py: the string values assigned to ``auth_source`` or to a ``*_AUTH_SOURCE`` constant, or passed as ``auth_source=``
  (the revocation guard itself only reads sources, so it is left out)
- app.middleware.revocation_guard::credential_class_of (POS: which credential class an admitted request belongs to)

[OUTPUT]
- Fails when the app can hand out an ``auth_source`` that is in neither table below, when a table lists one the app no longer
  hands out, or when ``credential_class_of`` places a source anywhere but where the table does. Only literals are read, so a
  source assembled at run time is not seen.

[POS]
tests/architecture/test_auth_source_revocation_classes.py - ``credential_class_of`` answers None for a source it does not know,
and a connection without a class is never closed by a revocation. A new way of being admitted would therefore stay open after
the credential it uses was revoked, unless someone decides where it belongs: into a class (and into ``credential_class_of``),
or into the sources no revocation reaches, with the reason.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.core.security.auth.connection_registry import CredentialClass
from app.middleware.revocation_guard import credential_class_of
from app.remote_access.trust_zone import AdmissionPath

_APP = Path(__file__).resolve().parents[2] / "app"
_GUARD = _APP / "middleware" / "revocation_guard.py"

# The class whose revocation closes the connections admitted on the source. ``loopback`` and ``tailscale`` are open to the
# network only off this machine; on the ``loopback_direct`` path they are the desktop shell itself, which carries no credential.
CLOSED_WITH: dict[str, CredentialClass] = {
    "webui_session": CredentialClass.BROWSER,
    "pair_token": CredentialClass.PAIR,
    "loopback": CredentialClass.OPEN_NETWORK,
    "tailscale": CredentialClass.OPEN_NETWORK,
}

# Sources no revocation reaches, and why.
OUT_OF_REACH: dict[str, str] = {
    "cp_proxy": "admitted on a credential of the control plane, which is not signed by the keys a revocation rotates",
    "sandbox_api_key": "admitted on a static key of the sandbox, which is not signed by the keys a revocation rotates",
    "e2ee_bootstrap": "the handshake needs no credential: it creates the session a token travels in",
}


def _is_source_name(target: ast.expr) -> bool:
    return isinstance(target, ast.Name) and (target.id == "auth_source" or target.id.endswith("_AUTH_SOURCE"))


def _literals(value: ast.expr | None) -> set[str]:
    """The strings a value can be: a literal, or either branch of a conditional expression."""
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        return {value.value}
    if isinstance(value, ast.IfExp):
        return _literals(value.body) | _literals(value.orelse)
    return set()


def _sources_in(tree: ast.AST) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(_is_source_name(target) for target in node.targets):
            found |= _literals(node.value)
        elif isinstance(node, ast.AnnAssign) and _is_source_name(node.target):
            found |= _literals(node.value)
        elif isinstance(node, ast.keyword) and node.arg == "auth_source":
            found |= _literals(node.value)
    return found


def _sources_the_app_hands_out() -> set[str]:
    found: set[str] = set()
    for path in sorted(_APP.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if path != _GUARD and "auth_source" in text.lower():
            found |= _sources_in(ast.parse(text, filename=str(path)))
    return found


def test_every_auth_source_the_app_hands_out_is_closed_by_a_revocation_or_listed_as_out_of_reach() -> None:
    handed_out = _sources_the_app_hands_out()
    classified = set(CLOSED_WITH) | set(OUT_OF_REACH)

    assert not CLOSED_WITH.keys() & OUT_OF_REACH.keys(), "a source is either closed by a revocation or out of its reach"
    assert handed_out - classified == set(), "unclassified: decide whether a revocation must close its connections"
    assert classified - handed_out == set(), "classified but no longer handed out: remove it from the table"


@pytest.mark.parametrize(("source", "credential_class"), sorted(CLOSED_WITH.items()))
def test_the_guard_places_a_source_in_the_class_of_this_table(source: str, credential_class: CredentialClass) -> None:
    assert credential_class_of({"auth_source": source, "admission_path": AdmissionPath.LAN_DIRECT.value}) is credential_class


@pytest.mark.parametrize("source", sorted(OUT_OF_REACH))
@pytest.mark.parametrize("admission_path", [path.value for path in AdmissionPath])
def test_the_guard_leaves_a_source_that_is_out_of_reach_unregistered(source: str, admission_path: str) -> None:
    assert credential_class_of({"auth_source": source, "admission_path": admission_path}) is None
