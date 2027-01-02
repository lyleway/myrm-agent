"""Unit tests for VaultCredentialService (real DB, no mocks)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from myrm_agent_harness.core.security.credential_binding import CredentialBinding
from myrm_agent_harness.core.security.credential_vault import get_global_credential_vault
from sqlalchemy import select

from app.database.connection import get_session
from app.database.models import VaultCredential
from app.services.security.vault_credential_service import VaultCredentialService


@pytest.fixture(autouse=True)
def _master_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from app.core.security.master_key import MasterKeyProvider

    MasterKeyProvider._reset_for_testing()
    monkeypatch.setenv("MYRM_MASTER_KEY", "test-master-key-vault-service")
    yield
    MasterKeyProvider._reset_for_testing()
    get_global_credential_vault().clear()


@pytest.mark.asyncio
async def test_save_and_sync_roundtrip() -> None:
    service = VaultCredentialService()
    await service.save_credential(
        label="svc-roundtrip",
        password="pw-123",
        totp_seed="JBSWY3DPEHPK3PXP",
        description="roundtrip test",
    )

    vault = get_global_credential_vault()
    assert vault.get_password("svc-roundtrip") == "pw-123"
    token = vault.get_totp_token("svc-roundtrip")
    assert len(token) == 6
    assert token.isdigit()

    vault.clear()
    await service.sync_all_to_vault()
    assert vault.get_password("svc-roundtrip") == "pw-123"


@pytest.mark.asyncio
async def test_update_description_only_preserves_vault_password() -> None:
    service = VaultCredentialService()
    await service.save_credential(label="svc-desc-only", password="keep-me")
    assert get_global_credential_vault().get_password("svc-desc-only") == "keep-me"

    await service.save_credential(label="svc-desc-only", description="metadata only")
    assert get_global_credential_vault().get_password("svc-desc-only") == "keep-me"


@pytest.mark.asyncio
async def test_delete_removes_from_vault() -> None:
    service = VaultCredentialService()
    await service.save_credential(label="svc-delete", password="pw-del")
    assert get_global_credential_vault().get_password("svc-delete") == "pw-del"

    deleted = await service.delete_credential("svc-delete")
    assert deleted is True
    with pytest.raises(KeyError):
        get_global_credential_vault().get_password("svc-delete")


@pytest.mark.asyncio
async def test_a_new_credential_starts_unbound() -> None:
    service = VaultCredentialService()
    cred = await service.save_credential(label="svc-unbound", password="pw")

    assert (cred.origin, cred.desktop_app_id) == (None, None)
    assert get_global_credential_vault().binding_of("svc-unbound") == CredentialBinding()


@pytest.mark.asyncio
async def test_a_binding_is_synced_to_the_vault_and_restored_on_startup() -> None:
    service = VaultCredentialService()
    binding = CredentialBinding.of(origin="https://bank.example.com", desktop_app_id="com.bank.app")
    await service.save_credential(label="svc-bound", password="pw", binding=binding)

    vault = get_global_credential_vault()
    assert vault.binding_of("svc-bound") == binding

    vault.clear()
    await service.sync_all_to_vault()
    assert vault.binding_of("svc-bound") == binding


@pytest.mark.asyncio
async def test_a_save_without_a_binding_keeps_the_stored_one() -> None:
    service = VaultCredentialService()
    binding = CredentialBinding.of(origin="https://bank.example.com", desktop_app_id=None)
    await service.save_credential(label="svc-keep-binding", password="pw", binding=binding)

    await service.save_credential(label="svc-keep-binding", description="metadata only")

    assert get_global_credential_vault().binding_of("svc-keep-binding") == binding


@pytest.mark.asyncio
async def test_an_empty_binding_unbinds_a_stored_credential() -> None:
    service = VaultCredentialService()
    await service.save_credential(
        label="svc-unbind",
        password="pw",
        binding=CredentialBinding.of(origin="https://bank.example.com", desktop_app_id=None),
    )

    await service.save_credential(label="svc-unbind", binding=CredentialBinding())

    assert get_global_credential_vault().binding_of("svc-unbind") == CredentialBinding()


@pytest.mark.asyncio
async def test_a_stored_place_that_no_longer_canonicalizes_leaves_the_login_unbound() -> None:
    service = VaultCredentialService()
    await service.save_credential(
        label="svc-corrupt",
        password="pw",
        binding=CredentialBinding.of(origin="https://bank.example.com", desktop_app_id=None),
    )
    async with get_session() as db:
        row = (await db.execute(select(VaultCredential).where(VaultCredential.label == "svc-corrupt"))).scalar_one()
        row.origin = "http://bank.example.com"
        await db.commit()

    vault = get_global_credential_vault()
    vault.clear()
    await service.sync_all_to_vault()

    assert vault.binding_of("svc-corrupt") == CredentialBinding()
    assert vault.get_password("svc-corrupt") == "pw"
