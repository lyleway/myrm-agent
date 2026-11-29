"""Who may list and import the conversations an agent saved on this machine: the deployment, then the connection."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from app.config.deploy_mode import get_deploy_mode
from app.platform_utils.deployment_capabilities import _reset_capabilities_cache_for_testing
from app.services.external_agents.session_import import Unavailable, import_unavailable


def _deploy(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    monkeypatch.setenv("DEPLOY_MODE", mode)
    get_deploy_mode.cache_clear()
    _reset_capabilities_cache_for_testing()


@pytest.fixture(autouse=True)
def _restore() -> Iterator[None]:
    yield
    get_deploy_mode.cache_clear()
    _reset_capabilities_cache_for_testing()


class TestAMachineOfTheUser:
    @pytest.mark.parametrize("mode", ["local", "tauri"])
    def test_a_connection_the_server_trusts_may(self, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
        _deploy(monkeypatch, mode)

        assert import_unavailable("local_trusted") is None

    @pytest.mark.parametrize("mode", ["local", "tauri"])
    def test_a_remote_connection_may_not(self, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
        _deploy(monkeypatch, mode)

        assert import_unavailable("remote_exposed") is Unavailable.REMOTE

    @pytest.mark.parametrize("zone", [None, "", "unknown-zone", "LOCAL_TRUSTED "])
    def test_a_connection_whose_zone_is_missing_or_unknown_may_not(
        self, monkeypatch: pytest.MonkeyPatch, zone: str | None
    ) -> None:
        _deploy(monkeypatch, "local")

        assert import_unavailable(zone) is Unavailable.REMOTE


class TestAManagedSandbox:
    @pytest.mark.parametrize("zone", ["local_trusted", "remote_exposed", None])
    def test_nobody_may_whatever_the_connection(self, monkeypatch: pytest.MonkeyPatch, zone: str | None) -> None:
        _deploy(monkeypatch, "sandbox")

        assert import_unavailable(zone) is Unavailable.DEPLOYMENT

    def test_the_deployment_is_named_before_the_connection(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _deploy(monkeypatch, "sandbox")

        assert import_unavailable("remote_exposed") is Unavailable.DEPLOYMENT
