"""The settings page shows the address a phone on the same Wi-Fi opens, and must show nothing, not a broken address,
when this machine has none.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.system.router import router


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/system")
    return TestClient(app)


def test_reports_the_lan_url_on_the_requested_port(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.api.system.router.get_local_ip", lambda: "10.1.2.3")

    response = client.get("/api/v1/system/local-network", params={"port": 3007})

    assert response.status_code == 200
    assert response.json() == {"ip": "10.1.2.3", "url": "http://10.1.2.3:3007", "hint": ""}


def test_reports_no_url_when_the_machine_has_no_lan_address(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.api.system.router.get_local_ip", lambda: "")

    response = client.get("/api/v1/system/local-network")

    body = response.json()
    assert response.status_code == 200
    assert body["ip"] == ""
    assert body["url"] == ""
    assert body["hint"]


@pytest.mark.parametrize("port", ["0", "65536", "abc"])
def test_rejects_a_port_that_is_not_a_port(client: TestClient, port: str) -> None:
    assert client.get("/api/v1/system/local-network", params={"port": port}).status_code == 422
