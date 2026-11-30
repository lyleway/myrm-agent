"""The relay address and token this desktop accepts, and how they are kept on disk."""

from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path

import pytest

from app.config.settings import settings
from app.remote_access.relay.config import (
    RelayConfigError,
    RelaySettings,
    delete_settings,
    load_settings,
    new_device_id,
    normalize_base_url,
    save_settings,
    validate_token,
)

_TOKEN = "k" * 32
_DEVICE = "d" * 22


@pytest.fixture(autouse=True)
def _state_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(settings.database, "state_dir", str(tmp_path))
    return tmp_path


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://relay.example.com", "https://relay.example.com"),
        ("  https://relay.example.com/  ", "https://relay.example.com"),
        ("HTTPS://Relay.Example.COM:8443", "https://relay.example.com:8443"),
        ("http://192.168.1.5:8787", "http://192.168.1.5:8787"),
        ("http://10.0.0.2", "http://10.0.0.2"),
        ("http://localhost:8787", "http://localhost:8787"),
        ("http://[::1]:8787", "http://[::1]:8787"),
        ("http://relay.local:8787", "http://relay.local:8787"),
        ("http://box.tail1234.ts.net", "http://box.tail1234.ts.net"),
        ("https://[2001:db8::7]:8443", "https://[2001:db8::7]:8443"),
    ],
)
def test_an_address_a_desktop_may_dial_is_reduced_to_its_origin(raw: str, expected: str) -> None:
    assert normalize_base_url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "relay.example.com",
        "ftp://relay.example.com",
        "javascript:alert(1)",
        "https://",
        "https://user:secret@relay.example.com",
        "https://relay.example.com/path",
        "https://relay.example.com/?q=1",
        "https://relay.example.com#fragment",
        "https://relay.example.com:99999",
        "https://relay.example.com:abc",
        "https://b\u00fccher.example",
        "https://" + "a" * 300 + ".example",
    ],
)
def test_an_address_that_is_not_a_plain_relay_origin_is_refused(raw: str) -> None:
    with pytest.raises(RelayConfigError):
        normalize_base_url(raw)


@pytest.mark.parametrize("raw", ["http://relay.example.com", "http://8.8.8.8:8787", "http://[2606:4700:4700::1111]"])
def test_plain_http_is_refused_for_anything_on_the_public_internet(raw: str) -> None:
    with pytest.raises(RelayConfigError, match="https"):
        normalize_base_url(raw)


def test_a_token_is_trimmed_and_must_be_long_printable_ascii_without_spaces() -> None:
    assert validate_token(f"  {_TOKEN}\n") == _TOKEN
    assert validate_token("a" * 24) == "a" * 24
    assert validate_token("a" * 256) == "a" * 256
    for bad in ("", "short", "a" * 23, "a" * 257, "a" * 12 + " " + "b" * 12, "a" * 30 + "\u00e9", "a" * 30 + "\x01"):
        with pytest.raises(RelayConfigError):
            validate_token(bad)


def test_a_new_device_id_has_the_shape_the_relay_accepts() -> None:
    first, second = new_device_id(), new_device_id()
    assert first != second
    assert re.fullmatch(r"[A-Za-z0-9_-]{22,64}", first)


def _settings(**changes: object) -> RelaySettings:
    values: dict[str, object] = {
        "base_url": "https://relay.example.com",
        "token": _TOKEN,
        "device_id": _DEVICE,
        "enabled": True,
    }
    values.update(changes)
    return RelaySettings(**values)  # type: ignore[arg-type]


def test_the_urls_a_phone_and_this_desktop_use_follow_from_the_address() -> None:
    secure = _settings(base_url="https://relay.example.com:8443")
    assert secure.host == "relay.example.com:8443"
    assert secure.scheme == "https"
    assert secure.socket_url == f"wss://relay.example.com:8443/v1/daemon?device={_DEVICE}"
    assert secure.link_base == f"https://relay.example.com:8443/d/{_DEVICE}"
    local = _settings(base_url="http://192.168.1.5:8787")
    assert local.socket_url == f"ws://192.168.1.5:8787/v1/daemon?device={_DEVICE}"
    assert local.link_base == f"http://192.168.1.5:8787/d/{_DEVICE}"


def test_saved_settings_load_back_unchanged(_state_dir: Path) -> None:
    value = _settings(enabled=False)
    save_settings(value)
    assert load_settings() == value
    assert (_state_dir / "webui" / "relay.json").is_file()


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_the_file_holding_the_token_is_private_and_leaves_no_temporary_file(_state_dir: Path) -> None:
    save_settings(_settings())
    save_settings(_settings(enabled=False))
    folder = _state_dir / "webui"
    assert stat.S_IMODE((folder / "relay.json").stat().st_mode) == 0o600
    assert [entry.name for entry in folder.iterdir()] == ["relay.json"]


def test_nothing_is_loaded_when_nothing_was_saved() -> None:
    assert load_settings() is None


def test_deleting_forgets_the_relay_and_is_idempotent(_state_dir: Path) -> None:
    save_settings(_settings())
    delete_settings()
    delete_settings()
    assert load_settings() is None
    assert not (_state_dir / "webui" / "relay.json").exists()


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        "[]",
        "{}",
        json.dumps({"v": 1, "baseUrl": "https://relay.example.com", "token": "short", "deviceId": _DEVICE, "enabled": True}),
        json.dumps({"v": 1, "baseUrl": "http://relay.example.com", "token": _TOKEN, "deviceId": _DEVICE, "enabled": True}),
        json.dumps({"v": 1, "baseUrl": "https://relay.example.com", "token": _TOKEN, "deviceId": "x", "enabled": True}),
        json.dumps({"v": 1, "baseUrl": "https://relay.example.com", "token": _TOKEN, "deviceId": 7, "enabled": True}),
        json.dumps({"v": 1, "baseUrl": "https://relay.example.com", "token": _TOKEN, "deviceId": _DEVICE, "enabled": "false"}),
        json.dumps({"v": 1, "baseUrl": "https://relay.example.com", "token": _TOKEN, "deviceId": _DEVICE}),
    ],
)
def test_a_damaged_or_tampered_file_is_ignored_instead_of_trusted(content: str, _state_dir: Path) -> None:
    folder = _state_dir / "webui"
    folder.mkdir()
    (folder / "relay.json").write_text(content, encoding="utf-8")
    assert load_settings() is None
