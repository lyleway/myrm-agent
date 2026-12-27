"""Credentials are revoked through one exit, and no middleware lands outside the revocation guard unseen.

[INPUT]
- app/**/*.py: every call of ``rotate_session_signing_key``, ``rotate_pairing_key``, ``connection_registry.revoke`` and
  ``add_middleware``, with the function that makes it

[OUTPUT]
- Fails when a signing key is rotated, the live connections are revoked, or a middleware is added anywhere but the
  sites listed below. It matches by name, so a callee renamed on import or reached through ``getattr`` is not seen.

[POS]
tests/architecture/test_credential_revocation_single_exit.py - a revocation that rotates the keys but leaves the open
sockets running, or closes the sockets but keeps the old keys valid, is half a revocation: the owner believes a lost
phone is signed out while its stream goes on. ``WebuiAuthService._revoke_credentials`` rotates the keys and closes the
connections in one fixed order, so a second caller of either half is the way to get one without the other. The guard
only sees what the middlewares inside it let through, so it has to stay outside everything that reads the identity or
writes the response: the only middleware registered after it is the trailing-slash alias, which rewrites the path and
never touches ``send``.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

_SERVER_ROOT = Path(__file__).resolve().parents[2]
_APP = _SERVER_ROOT / "app"

_AUTH_SERVICE = "app/services/webui/auth_service.py"
_EXIT = (_AUTH_SERVICE, "_revoke_credentials")
_KEY_ROTATIONS = frozenset({"rotate_session_signing_key", "rotate_pairing_key"})
# The session key file is also created the first time it is read; that is not a revocation.
_KEY_ROTATION_SITES = frozenset({_EXIT, ("app/services/webui/session.py", "_load_or_create_key")})
_REVOKE = "revoke"
_REGISTRY = "connection_registry"
_ADD_MIDDLEWARE = "add_middleware"
_MIDDLEWARE_SITES = frozenset(
    {
        ("app/server/middlewares.py", "register_middlewares"),
        ("app/middleware/trailing_slash_alias.py", "register_trailing_slash_aliases"),
    }
)

Site = tuple[str, str]


class _Calls(ast.NodeVisitor):
    """``(line, callee name, enclosing function)`` for each call whose callee name is in ``names``.

    A method call matches by its attribute name; for ``receivers`` (when given) only when the object is one of those names.
    """

    def __init__(self, names: frozenset[str], receivers: frozenset[str] | None = None) -> None:
        self.sites: list[tuple[int, str, str]] = []
        self._names = names
        self._receivers = receivers
        self._scope: list[str] = []

    def _enter(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self._scope.append(node.name)
        self.generic_visit(node)
        self._scope.pop()

    visit_FunctionDef = _enter
    visit_AsyncFunctionDef = _enter

    def visit_Call(self, node: ast.Call) -> None:
        name = self._callee(node.func)
        if name in self._names:
            self.sites.append((node.lineno, name, self._scope[-1] if self._scope else "<module>"))
        self.generic_visit(node)

    def _callee(self, func: ast.expr) -> str | None:
        if isinstance(func, ast.Name):
            return func.id if self._receivers is None else None
        if isinstance(func, ast.Attribute):
            if self._receivers is None or (isinstance(func.value, ast.Name) and func.value.id in self._receivers):
                return func.attr
        return None


def calls_in(source: str, names: frozenset[str], receivers: frozenset[str] | None = None) -> list[tuple[int, str, str]]:
    visitor = _Calls(names, receivers)
    visitor.visit(ast.parse(source))
    return visitor.sites


def _sources() -> Iterator[tuple[str, str]]:
    """``(path relative to the server root, source)`` of each Python file under ``app``."""
    for path in sorted(_APP.rglob("*.py")):
        yield path.relative_to(_SERVER_ROOT).as_posix(), path.read_text(encoding="utf-8")


def _sites(names: frozenset[str], receivers: frozenset[str] | None = None) -> list[tuple[Site, int]]:
    """``((path, function), line)`` of each call under ``app``."""
    return [((rel, scope), line) for rel, source in _sources() for line, _, scope in calls_in(source, names, receivers)]


def test_the_detector_sees_plain_calls_method_calls_and_module_level_calls() -> None:
    source = (
        "rotate_pairing_key()\n"
        "def outer():\n"
        "    async def inner():\n"
        "        session.rotate_session_signing_key()\n"
        "        return rotate_pairing_key\n"
    )

    assert calls_in(source, _KEY_ROTATIONS) == [(1, "rotate_pairing_key", "<module>"), (4, "rotate_session_signing_key", "inner")]


def test_a_revoke_call_matches_only_on_the_registry() -> None:
    source = "await connection_registry.revoke(classes)\nawait other.revoke(classes)\nrevoke(classes)\n"

    assert calls_in(source, frozenset({_REVOKE}), frozenset({_REGISTRY})) == [(1, "revoke", "<module>")]


def test_the_exit_and_the_first_use_of_the_session_key_are_where_the_scan_expects_them() -> None:
    rotation_sites = {site for site, _ in _sites(_KEY_ROTATIONS)}

    assert rotation_sites == _KEY_ROTATION_SITES
    assert [site for site, _ in _sites(frozenset({_REVOKE}), frozenset({_REGISTRY}))] == [_EXIT]
    assert {site for site, _ in _sites(frozenset({_ADD_MIDDLEWARE}), frozenset({"app"}))} <= _MIDDLEWARE_SITES


def test_the_signing_keys_are_rotated_only_by_the_exit() -> None:
    offenders = [
        f"{rel}:{line}: rotates a key in {scope}()"
        for (rel, scope), line in _sites(_KEY_ROTATIONS)
        if (rel, scope) not in _KEY_ROTATION_SITES
    ]

    assert not offenders, "revoke credentials through WebuiAuthService._revoke_credentials():\n" + "\n".join(offenders)


def test_the_live_connections_are_revoked_only_by_the_exit() -> None:
    offenders = [
        f"{rel}:{line}: revokes connections in {scope}()"
        for (rel, scope), line in _sites(frozenset({_REVOKE}), frozenset({_REGISTRY}))
        if (rel, scope) != _EXIT
    ]

    assert not offenders, "revoke credentials through WebuiAuthService._revoke_credentials():\n" + "\n".join(offenders)


def test_middlewares_are_added_only_where_the_guard_stays_outside_them() -> None:
    offenders = [
        f"{rel}:{line}: adds a middleware in {scope}()"
        for (rel, scope), line in _sites(frozenset({_ADD_MIDDLEWARE}))
        if (rel, scope) not in _MIDDLEWARE_SITES
    ]

    assert not offenders, (
        "register it in app.server.middlewares.register_middlewares(), before RevocationGuardMiddleware:\n" + "\n".join(offenders)
    )
