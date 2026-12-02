"""Pairing links: the secret rides in the fragment, and the link is built on the address a phone can reach."""

from __future__ import annotations

from urllib.parse import parse_qs

import pytest

from app.config.settings import settings
from app.remote_access.e2ee.keystore import load_or_create_daemon_keypair
from app.remote_access.pairing import BROWSER_TAKEOVER_PURPOSE, MOBILE_HUB_CONTROL_PURPOSE
from app.remote_access.pairing_links import mobile_path_for_pairing_token, mobile_url_for_path, pairing_fragment
from app.remote_access.relay import LinkState, RelayManager
from app.remote_access.relay.config import RelaySettings

_PUBLIC = "https://abc.trycloudflare.com"
_RELAY = "https://relay.example.com"
_LAN = "http://10.1.2.3:3000"
_DEVICE = "d" * 22


@pytest.fixture(autouse=True)
def _state_dir(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.database, "state_dir", str(tmp_path))


@pytest.fixture(autouse=True)
def _no_lan(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whether this machine's frontend answers on the network must not decide these tests."""
    _lan(monkeypatch, "")


def _lan(monkeypatch: pytest.MonkeyPatch, base: str) -> None:
    async def _resolve() -> str:
        return base

    monkeypatch.setattr("app.core.infra.ingress.resolve_lan_link_base", _resolve)


def _serve_from(monkeypatch: pytest.MonkeyPatch, base: str) -> None:
    async def _base(fallback: str = "") -> str:
        return base or fallback

    monkeypatch.setattr("app.core.infra.ingress.resolve_public_link_base", _base)


def _relay(monkeypatch: pytest.MonkeyPatch, state: LinkState) -> None:
    manager = RelayManager()
    manager._settings = RelaySettings(base_url=_RELAY, token="k" * 32, device_id=_DEVICE, enabled=True)
    manager._state = state
    monkeypatch.setattr("app.remote_access.relay.manager._manager", manager)


def _fragment_of(path: str) -> dict[str, list[str]]:
    return parse_qs(path.split("#", 1)[1], strict_parsing=True)


def test_the_fragment_holds_the_desktop_key_and_the_token() -> None:
    fragment = _fragment_of(f"/mobile{pairing_fragment('the-token')}")

    assert fragment == {"e2ee": [load_or_create_daemon_keypair().public_key_b64], "pair": ["the-token"]}


def test_a_token_cannot_break_out_of_the_fragment() -> None:
    fragment = _fragment_of(f"/mobile{pairing_fragment('a&e2ee=other#b')}")

    assert fragment["pair"] == ["a&e2ee=other#b"]
    assert fragment["e2ee"] == [load_or_create_daemon_keypair().public_key_b64]


@pytest.mark.parametrize(
    ("purpose", "chat_id", "path"),
    [
        (MOBILE_HUB_CONTROL_PURPOSE, None, "/mobile"),
        (MOBILE_HUB_CONTROL_PURPOSE, "chat-1", "/mobile/status/chat-1"),
        (BROWSER_TAKEOVER_PURPOSE, "chat-1", "/mobile/takeover/chat-1"),
        (BROWSER_TAKEOVER_PURPOSE, None, "/mobile"),
    ],
)
def test_the_path_names_the_page_and_nothing_secret_is_in_front_of_the_fragment(
    purpose: str, chat_id: str | None, path: str
) -> None:
    link = mobile_path_for_pairing_token(token="the-token", purpose=purpose, chat_id=chat_id)

    assert link.split("#", 1)[0] == path
    assert "the-token" not in link.split("#", 1)[0]
    assert _fragment_of(link)["pair"] == ["the-token"]


async def test_the_url_is_built_on_a_connected_relay_and_not_on_the_public_address(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve_from(monkeypatch, _PUBLIC)
    _relay(monkeypatch, LinkState.CONNECTED)

    assert await mobile_url_for_path("/mobile/status/chat-1#x=1") == f"{_RELAY}/d/{_DEVICE}/mobile/status/chat-1#x=1"


async def test_the_url_is_built_on_the_public_address_while_the_relay_is_not_connected(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve_from(monkeypatch, _PUBLIC)
    _relay(monkeypatch, LinkState.CONNECTING)

    assert await mobile_url_for_path("mobile") == f"{_PUBLIC}/mobile"


async def test_there_is_no_url_without_any_address(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve_from(monkeypatch, "")

    assert await mobile_url_for_path("/mobile") is None


async def test_the_url_is_built_on_the_lan_address_when_nothing_public_exists(monkeypatch: pytest.MonkeyPatch) -> None:
    """A phone on the same Wi-Fi opens the desktop's own address: no relay or tunnel is needed."""
    _serve_from(monkeypatch, "")
    _lan(monkeypatch, _LAN)

    assert await mobile_url_for_path("/mobile/status/chat-1#x=1") == f"{_LAN}/mobile/status/chat-1#x=1"


async def test_the_lan_address_never_outranks_the_public_one(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve_from(monkeypatch, _PUBLIC)
    _lan(monkeypatch, _LAN)

    assert await mobile_url_for_path("/mobile") == f"{_PUBLIC}/mobile"
