"""Integration tests for vault credentials REST API (no mocks, real DB)."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient
from myrm_agent_harness.core.security.credential_binding import CredentialBinding
from myrm_agent_harness.core.security.credential_vault import get_global_credential_vault

from app.services.security import vault_credential_service
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="security")


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture(autouse=True)
def _empty_global_vault() -> Iterator[None]:
    """Every credential the API stores is synced into the process-wide vault; no later test may see them."""
    yield
    get_global_credential_vault().clear()


def test_create_vault_credential_syncs_to_global_vault(client: TestClient) -> None:
    get_global_credential_vault().clear()
    response = client.post(
        "/api/v1/security/vault-credentials",
        json={
            "label": "api-vault-sync",
            "password": "api-sync-pw",
            "totp_seed": "JBSWY3DPEHPK3PXP",
        },
    )
    assert response.status_code == 201
    assert get_global_credential_vault().get_password("api-vault-sync") == "api-sync-pw"
    token = get_global_credential_vault().get_totp_token("api-vault-sync")
    assert len(token) == 6 and token.isdigit()


def test_update_vault_credential_description_preserves_global_vault(client: TestClient) -> None:
    get_global_credential_vault().clear()
    client.post(
        "/api/v1/security/vault-credentials",
        json={"label": "api-desc-only", "password": "persist-pw"},
    )
    response = client.put(
        "/api/v1/security/vault-credentials/api-desc-only",
        json={"description": "desc changed only"},
    )
    assert response.status_code == 200
    assert get_global_credential_vault().get_password("api-desc-only") == "persist-pw"


def test_create_vault_credential(client: TestClient) -> None:
    response = client.post(
        "/api/v1/security/vault-credentials",
        json={
            "label": "test-cred-1",
            "password": "test-password-123",
            "description": "Test credential",
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert data["label"] == "test-cred-1"
    assert data["has_password"] is True
    assert data["has_totp_seed"] is False
    assert data["description"] == "Test credential"


def test_list_vault_credentials(client: TestClient) -> None:
    client.post(
        "/api/v1/security/vault-credentials",
        json={
            "label": "test-cred-2",
            "password": "test-password-456",
        },
    )

    response = client.get("/api/v1/security/vault-credentials")
    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)
    assert len(data) >= 1
    assert any(c["label"] == "test-cred-2" for c in data)

    for cred in data:
        assert "password" not in cred
        assert "encrypted_password" not in cred


def test_delete_vault_credential(client: TestClient) -> None:
    client.post(
        "/api/v1/security/vault-credentials",
        json={
            "label": "test-cred-3",
            "password": "test-password-789",
        },
    )

    response = client.delete("/api/v1/security/vault-credentials/test-cred-3")
    assert response.status_code == 204

    list_response = client.get("/api/v1/security/vault-credentials")
    data = list_response.json()
    assert not any(c["label"] == "test-cred-3" for c in data)


def test_create_vault_credential_requires_secret(client: TestClient) -> None:
    response = client.post(
        "/api/v1/security/vault-credentials",
        json={"label": "empty-cred"},
    )
    assert response.status_code == 400
    assert "password or totp_seed" in response.json()["detail"]


def test_create_vault_credential_conflict(client: TestClient) -> None:
    payload = {"label": "dup-cred", "password": "pw1"}
    assert client.post("/api/v1/security/vault-credentials", json=payload).status_code == 201
    response = client.post("/api/v1/security/vault-credentials", json=payload)
    assert response.status_code == 409


def test_create_totp_only_credential(client: TestClient) -> None:
    response = client.post(
        "/api/v1/security/vault-credentials",
        json={
            "label": "totp-only-cred",
            "totp_seed": "JBSWY3DPEHPK3PXP",
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert data["has_totp_seed"] is True
    assert data["has_password"] is False


def test_update_vault_credential(client: TestClient) -> None:
    client.post(
        "/api/v1/security/vault-credentials",
        json={"label": "upd-cred", "password": "old-pw"},
    )
    response = client.put(
        "/api/v1/security/vault-credentials/upd-cred",
        json={"password": "new-pw", "description": "updated"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["description"] == "updated"
    assert data["has_password"] is True


def test_delete_nonexistent_returns_404(client: TestClient) -> None:
    response = client.delete("/api/v1/security/vault-credentials/no-such-label")
    assert response.status_code == 404


def test_update_nonexistent_returns_404(client: TestClient) -> None:
    response = client.put(
        "/api/v1/security/vault-credentials/no-such-label",
        json={"password": "x"},
    )
    assert response.status_code == 404


def test_create_stores_the_binding_in_canonical_form_and_syncs_it(client: TestClient) -> None:
    response = client.post(
        "/api/v1/security/vault-credentials",
        json={
            "label": "api-bound",
            "password": "pw",
            "origin": "https://Bank.Example.com/",
            "desktop_app_id": " Com.Bank.App ",
        },
    )
    assert response.status_code == 201
    assert response.json()["origin"] == "https://bank.example.com"
    assert response.json()["desktop_app_id"] == "com.bank.app"
    assert get_global_credential_vault().binding_of("api-bound") == CredentialBinding(
        origin="https://bank.example.com", desktop_app_id="com.bank.app"
    )


def test_create_without_a_binding_is_unbound(client: TestClient) -> None:
    response = client.post("/api/v1/security/vault-credentials", json={"label": "api-unbound", "password": "pw"})
    assert response.status_code == 201
    assert response.json()["origin"] is None
    assert response.json()["desktop_app_id"] is None
    assert get_global_credential_vault().binding_of("api-unbound") == CredentialBinding()


@pytest.mark.parametrize(
    ("field", "value", "detail"),
    [
        ("origin", "bank.example.com", "origin must be"),
        ("origin", "http://bank.example.com", "origin must be"),
        ("origin", "https://bank.example.com/login", "origin must be"),
        ("desktop_app_id", "x" * 256, "desktop app id must be"),
    ],
)
def test_create_refuses_a_binding_that_cannot_match_exactly(client: TestClient, field: str, value: str, detail: str) -> None:
    response = client.post(
        "/api/v1/security/vault-credentials",
        json={"label": "api-bad-binding", "password": "pw", field: value},
    )
    assert response.status_code == 400
    assert detail in response.json()["detail"]
    assert get_global_credential_vault().binding_of("api-bad-binding") is None


def test_update_changes_only_the_place_it_names(client: TestClient) -> None:
    client.post(
        "/api/v1/security/vault-credentials",
        json={
            "label": "api-partial",
            "password": "pw",
            "origin": "https://bank.example.com",
            "desktop_app_id": "com.bank.app",
        },
    )

    response = client.put("/api/v1/security/vault-credentials/api-partial", json={"origin": "https://login.example.com"})
    assert response.status_code == 200
    assert response.json()["origin"] == "https://login.example.com"
    assert response.json()["desktop_app_id"] == "com.bank.app"

    response = client.put("/api/v1/security/vault-credentials/api-partial", json={"description": "metadata only"})
    assert response.status_code == 200
    assert get_global_credential_vault().binding_of("api-partial") == CredentialBinding(
        origin="https://login.example.com", desktop_app_id="com.bank.app"
    )


@pytest.mark.parametrize("cleared", [None, "   "])
def test_an_explicit_null_or_blank_clears_one_place_and_keeps_the_other(client: TestClient, cleared: str | None) -> None:
    client.post(
        "/api/v1/security/vault-credentials",
        json={
            "label": "api-clear",
            "password": "pw",
            "origin": "https://bank.example.com",
            "desktop_app_id": "com.bank.app",
        },
    )

    response = client.put("/api/v1/security/vault-credentials/api-clear", json={"origin": cleared})
    assert response.status_code == 200
    assert response.json()["origin"] is None
    assert response.json()["desktop_app_id"] == "com.bank.app"


def test_a_refused_binding_on_update_leaves_the_stored_binding(client: TestClient) -> None:
    client.post(
        "/api/v1/security/vault-credentials",
        json={"label": "api-refused", "password": "pw", "origin": "https://bank.example.com"},
    )

    response = client.put("/api/v1/security/vault-credentials/api-refused", json={"origin": "http://bank.example.com"})
    assert response.status_code == 400
    listed = next(c for c in client.get("/api/v1/security/vault-credentials").json() if c["label"] == "api-refused")
    assert listed["origin"] == "https://bank.example.com"
    assert get_global_credential_vault().binding_of("api-refused") == CredentialBinding(origin="https://bank.example.com")


@pytest.fixture
def browser_without_devtools(monkeypatch: pytest.MonkeyPatch) -> None:
    """A live browser context that cannot clear storage, as a Firefox-based context is: the pool holds it, no DevTools."""
    context = MagicMock()
    context.cookies = AsyncMock(return_value=[])
    context.pages = []
    context.new_page = AsyncMock(return_value=MagicMock(close=AsyncMock()))
    context.new_cdp_session = AsyncMock(side_effect=RuntimeError("DevTools protocol unavailable"))
    pool = MagicMock()
    pool.held_contexts.return_value = [context]
    monkeypatch.setattr(vault_credential_service, "running_browser_pool", AsyncMock(return_value=pool))


def test_delete_is_refused_with_409_while_a_browser_cannot_sign_out(client: TestClient, browser_without_devtools: None) -> None:
    client.post(
        "/api/v1/security/vault-credentials",
        json={"label": "api-blocked-delete", "password": "pw", "origin": "https://bank.example.com"},
    )

    response = client.delete("/api/v1/security/vault-credentials/api-blocked-delete")
    assert response.status_code == 409
    assert "Close it, then try again" in response.json()["detail"]
    listed = [c["label"] for c in client.get("/api/v1/security/vault-credentials").json()]
    assert "api-blocked-delete" in listed


def test_rebind_is_refused_with_409_while_a_browser_cannot_sign_out(client: TestClient, browser_without_devtools: None) -> None:
    client.post(
        "/api/v1/security/vault-credentials",
        json={"label": "api-blocked-rebind", "password": "pw", "origin": "https://bank.example.com"},
    )

    response = client.put("/api/v1/security/vault-credentials/api-blocked-rebind", json={"origin": "https://shop.example.com"})
    assert response.status_code == 409
    listed = next(c for c in client.get("/api/v1/security/vault-credentials").json() if c["label"] == "api-blocked-rebind")
    assert listed["origin"] == "https://bank.example.com"
