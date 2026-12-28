"""Unit tests for the LIVE E2E provider-config restore: a failed restore must keep the developer's snapshot."""

from __future__ import annotations

from pathlib import Path

import cdp_chat.support as chat_support
import pytest

from tests.support import e2e_provider_restore as restore

_API_URL = "http://127.0.0.1:18001"
_DEVELOPER_PROVIDERS: dict[str, object] = {"openai": {"apiKey": "developer-key"}}


@pytest.fixture(autouse=True)
def _snapshot_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The default snapshot directory is the developer's real dev data dir; tests must never touch it.
    monkeypatch.setenv("MYRM_DATA_DIR", str(tmp_path))


def _write_snapshot(holders: int) -> Path:
    path = restore._snapshot_path(_API_URL)
    restore._write_snapshot(path, {"api_url": _API_URL, "holders": holders, "providers": _DEVELOPER_PROVIDERS})
    return path


def test_last_holder_restores_providers_and_drops_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    writes: list[tuple[str, object, str | None]] = []
    monkeypatch.setattr(
        chat_support,
        "put_config_value",
        lambda key, value, *, api_url=None: writes.append((key, value, api_url)),
    )
    path = _write_snapshot(holders=1)

    restore._release_provider_config_restore(str(path))

    assert writes == [("providers", _DEVELOPER_PROVIDERS, _API_URL)]
    assert not path.exists()


def test_failed_restore_keeps_snapshot_and_resets_holders_for_retry(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def _backend_down(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("backend down")

    monkeypatch.setattr(chat_support, "put_config_value", _backend_down)
    path = _write_snapshot(holders=1)

    restore._release_provider_config_restore(str(path))

    assert restore._read_snapshot(path) == {"api_url": _API_URL, "holders": 0, "providers": _DEVELOPER_PROVIDERS}
    assert "backend down" in capsys.readouterr().err


def test_non_last_holder_only_counts_out(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[object, ...]] = []
    monkeypatch.setattr(chat_support, "put_config_value", lambda *args, **_kwargs: calls.append(args))
    path = _write_snapshot(holders=2)

    restore._release_provider_config_restore(str(path))

    assert calls == []
    assert restore._read_snapshot(path) == {"api_url": _API_URL, "holders": 1, "providers": _DEVELOPER_PROVIDERS}
