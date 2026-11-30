"""The relay this desktop dials, validated and kept next to the other daemon secrets.

[INPUT]
- app.config.settings (POS: state directory)
- app.remote_access.trust_zone (POS: public-host test)

[OUTPUT]
- RelaySettings: address, token, device id and the switch, with the derived socket URL, host and shared link
- normalize_base_url / validate_token: the rules a relay address and its token must meet
- load_settings / save_settings / delete_settings: persistence (0600, replaced atomically)
- RelayConfigError: the English reason a value is refused

[POS]
The token is a bearer secret for the relay, so the file is created private and swapped in whole: a crash never leaves
a half-written file, and no other user can read it at any moment. The device id is the routing capability of this
desktop on the relay (128 random bits) and stays stable so paired phones keep working across restarts.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import secrets
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from app.config.settings import settings
from app.remote_access.trust_zone import is_public_host

logger = logging.getLogger(__name__)

_FILE = Path("webui") / "relay.json"
_VERSION = 1
_MAX_URL_CHARS = 256
# The relay accepts exactly this shape as a device id, so a stored value outside it can never connect.
_DEVICE_ID = re.compile(r"[A-Za-z0-9_-]{22,64}")
MIN_TOKEN_CHARS = 24
MAX_TOKEN_CHARS = 256


class RelayConfigError(ValueError):
    """A relay address or token this desktop will not use."""


@dataclass(frozen=True, slots=True)
class RelaySettings:
    base_url: str
    token: str
    device_id: str
    enabled: bool

    @property
    def host(self) -> str:
        return urlsplit(self.base_url).netloc

    @property
    def scheme(self) -> str:
        return urlsplit(self.base_url).scheme

    @property
    def socket_url(self) -> str:
        socket_scheme = "wss" if self.scheme == "https" else "ws"
        return f"{socket_scheme}://{self.host}/v1/daemon?device={self.device_id}"

    @property
    def link_base(self) -> str:
        """Where a phone's link starts: the relay's landing for this device, which sets the routing cookie."""
        return f"{self.base_url}/d/{self.device_id}"


def normalize_base_url(raw: str) -> str:
    """The relay's origin (scheme, host, port), or RelayConfigError when it is not one this desktop may dial.

    Plain ``http`` is accepted only for hosts that are not on the public internet: a token and the phones' traffic
    must not cross it in the clear.
    """
    text = raw.strip()
    if not text or len(text) > _MAX_URL_CHARS:
        raise RelayConfigError("Relay address is empty or too long")
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        raise RelayConfigError("Relay address is not a valid URL") from None
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise RelayConfigError("Relay address must start with https:// (or http:// for a private network)")
    if parts.username or parts.password or parts.query or parts.fragment or parts.path not in {"", "/"}:
        raise RelayConfigError("Relay address must be only a host and an optional port")
    host = parts.hostname.lower()
    if not host.isascii():
        raise RelayConfigError("Relay host must be ASCII (use the punycode form of an international name)")
    if parts.scheme == "http" and is_public_host(host):
        raise RelayConfigError("A relay on the public internet must use https://")
    bracketed = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{bracketed}" + (f":{port}" if port else "")


def validate_token(token: str) -> str:
    stripped = token.strip()
    if not MIN_TOKEN_CHARS <= len(stripped) <= MAX_TOKEN_CHARS or not stripped.isascii() or not stripped.isprintable():
        raise RelayConfigError(f"Relay token must be {MIN_TOKEN_CHARS} to {MAX_TOKEN_CHARS} printable ASCII characters")
    if any(char.isspace() for char in stripped):
        raise RelayConfigError("Relay token must not contain whitespace")
    return stripped


def new_device_id() -> str:
    return secrets.token_urlsafe(16)


def _path() -> Path:
    return Path(settings.database.state_dir) / _FILE


def load_settings() -> RelaySettings | None:
    path = _path()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        device_id, enabled = payload["deviceId"], payload["enabled"]
        if not isinstance(device_id, str) or not _DEVICE_ID.fullmatch(device_id) or not isinstance(enabled, bool):
            raise RelayConfigError("Stored device id or switch is malformed")
        loaded = RelaySettings(
            base_url=normalize_base_url(str(payload["baseUrl"])),
            token=validate_token(str(payload["token"])),
            device_id=device_id,
            enabled=enabled,
        )
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("Ignoring unreadable relay settings at %s: %s", path, exc)
        return None
    return loaded


def save_settings(value: RelaySettings) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(
        {
            "v": _VERSION,
            "baseUrl": value.base_url,
            "token": value.token,
            "deviceId": value.device_id,
            "enabled": value.enabled,
        },
        separators=(",", ":"),
    )
    # mkstemp creates the file private (0600); replacing it swaps the whole file or none of it.
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".relay-", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(body)
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)
        raise


def delete_settings() -> None:
    with contextlib.suppress(FileNotFoundError):
        _path().unlink()
