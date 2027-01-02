"""Where a saved credential may be filled: one web origin, one desktop application, or nowhere.

[INPUT]
- urllib.parse::urlsplit (POS: splits the origin the user typed into its parts)

[OUTPUT]
- CredentialBinding: the origin and the desktop application a credential is bound to, None where unbound
- normalize_origin: the canonical origin of a website, spelled the way a browser spells location.origin
- normalize_desktop_app_id: the canonical id of a desktop application, spelled the way the desktop snapshot reports it
- SignOutBlockedError: a website's sign-out cannot complete, so the credential bound to it must keep its binding

[POS]
Shared by the vault, which stores the binding, and the server, which validates what a user types, so both spell a
binding one way. A credential without a binding is never filled: the binding is the only thing that decides where a
secret may go. The sign-out error lives here too, so the server can map it without loading the browser stack.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final
from urllib.parse import urlsplit

_DEFAULT_PORTS: Final[dict[str, int]] = {"https": 443, "http": 80}
_LOOPBACK_HOSTS: Final = frozenset({"localhost", "127.0.0.1", "::1"})
_MAX_APP_ID_LENGTH: Final = 255
# Both places are stored in columns of this length, so every canonical value fits.
_MAX_ORIGIN_LENGTH: Final = 255
_ORIGIN_RULE: Final = (
    "origin must be https://host[:port] (http only for localhost, 127.0.0.1 or [::1]), with no path, query, "
    "fragment, user information or wildcard, and an ASCII host"
)


def normalize_origin(raw: str) -> str:
    """The origin ``scheme://host[:port]`` of a website, spelled the way a browser spells ``location.origin``.

    Only https is accepted, and http for a loopback host, where a local dev server has no certificate. The match is
    exact, so an origin the browser would spell differently is refused rather than stored as a near miss. The error
    never quotes the input: a pasted URL may carry a token.

    Raises:
        ValueError: The text is not a plain origin that can be matched exactly.
    """
    text = raw.strip().removesuffix("/")
    # Invisible characters (a bidi override, a control byte) would make the stored origin read differently on the card.
    if not text or not text.isprintable() or any(character.isspace() for character in text):
        raise ValueError(_ORIGIN_RULE)
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError as error:
        raise ValueError(_ORIGIN_RULE) from error
    host = parts.hostname or ""
    scheme = parts.scheme
    if (
        scheme not in _DEFAULT_PORTS
        or not host
        or not host.isascii()
        or "*" in host
        or parts.path
        or parts.query
        or parts.fragment
        or "@" in parts.netloc
        or (scheme == "http" and host not in _LOOPBACK_HOSTS)
    ):
        raise ValueError(_ORIGIN_RULE)
    host_text = f"[{host}]" if ":" in host else host
    port_text = f":{port}" if port is not None and port != _DEFAULT_PORTS[scheme] else ""
    origin = f"{scheme}://{host_text}{port_text}"
    if len(origin) > _MAX_ORIGIN_LENGTH:
        raise ValueError(f"origin must be at most {_MAX_ORIGIN_LENGTH} characters")
    return origin


def normalize_desktop_app_id(raw: str) -> str:
    """The desktop application id, lowercased: the comparison with the foreground application is case-insensitive.

    Raises:
        ValueError: The id is empty, too long, or holds text that does not print.
    """
    app_id = raw.strip().lower()
    if not app_id or len(app_id) > _MAX_APP_ID_LENGTH or not app_id.isprintable():
        raise ValueError(f"desktop app id must be 1 to {_MAX_APP_ID_LENGTH} printable characters")
    return app_id


def _canonical(value: str | None, normalize: Callable[[str], str]) -> str | None:
    """A blank value means unbound; any other value is canonicalized or refused."""
    if value is None or not value.strip():
        return None
    return normalize(value)


@dataclass(frozen=True, slots=True)
class CredentialBinding:
    """The two places a credential may be filled; a place left None is not an allowed target."""

    origin: str | None = None
    desktop_app_id: str | None = None

    @classmethod
    def of(cls, *, origin: str | None, desktop_app_id: str | None) -> CredentialBinding:
        """The binding of what a user typed, canonicalized; a blank value is unbound.

        Raises:
            ValueError: A value is not a plain https origin (or loopback http origin) or a usable desktop app id.
        """
        return cls(
            origin=_canonical(origin, normalize_origin),
            desktop_app_id=_canonical(desktop_app_id, normalize_desktop_app_id),
        )

    def allows_desktop_app(self, app_id: str) -> bool:
        """Whether the foreground application with this id is the one the credential is bound to."""
        return self.desktop_app_id is not None and self.desktop_app_id == app_id.strip().lower()


class SignOutBlockedError(RuntimeError):
    """A browser that is still open cannot clear a website's storage, so the sign-out is not complete."""
