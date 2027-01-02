"""Unit tests for VaultCredentialService (real DB, no mocks).

The browsers and the saved sessions a sign-out reaches are stood in for by a recorder, so no test touches a live pool or
the state directory.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from myrm_agent_harness.core.security.credential_binding import CredentialBinding
from myrm_agent_harness.core.security.credential_vault import get_global_credential_vault
from sqlalchemy import select

from app.database.connection import get_session
from app.database.models import VaultCredential
from app.services.security.vault_credential_service import VaultCredentialService

_SERVICE = "app.services.security.vault_credential_service"
_BANK = "https://bank.example.com"
_PORTAL = "https://portal.example.com"


class SignOuts:
    """What a sign-out reached: each website it was asked for, with the credentials stored when it ran."""

    def __init__(self) -> None:
        self.origins: list[str] = []
        self.stored_at_sign_out: list[dict[str, str | None]] = []
        self.swept: list[str] = []
        self.fail: Exception | None = None

    async def sign_out(self, contexts: object, origin: str) -> None:
        self.origins.append(origin)
        self.stored_at_sign_out.append(await _stored_origins())
        if self.fail is not None:
            raise self.fail

    async def sweep(self, vault: object, origin: str) -> list[str]:
        self.swept.append(origin)
        return []


async def _stored_origins() -> dict[str, str | None]:
    async with get_session() as db:
        rows = (await db.execute(select(VaultCredential.label, VaultCredential.origin))).all()
    return {label: origin for label, origin in rows}


async def _store_origin(label: str, origin: str) -> None:
    """Replace the stored place of a credential with a value the binding rules no longer accept."""
    async with get_session() as db:
        row = (await db.execute(select(VaultCredential).where(VaultCredential.label == label))).scalar_one()
        row.origin = origin
        await db.commit()


@pytest.fixture(autouse=True)
def _master_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    from app.core.security.master_key import MasterKeyProvider

    MasterKeyProvider._reset_for_testing()
    monkeypatch.setenv("MYRM_MASTER_KEY", "test-master-key-vault-service")
    yield
    MasterKeyProvider._reset_for_testing()
    get_global_credential_vault().clear()


@pytest.fixture
def sign_outs(monkeypatch: pytest.MonkeyPatch) -> SignOuts:
    record = SignOuts()

    async def no_pool() -> None:
        return None

    monkeypatch.setattr(f"{_SERVICE}.running_browser_pool", no_pool)
    monkeypatch.setattr(f"{_SERVICE}.all_session_vaults", lambda: [object()])
    # The sign-out imports these when it runs, so they are replaced on the facade it imports from.
    monkeypatch.setattr("myrm_agent_harness.api.security.sign_out_of_contexts", record.sign_out)
    monkeypatch.setattr("myrm_agent_harness.api.security.delete_saved_sessions_of", record.sweep)
    return record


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
    await _store_origin("svc-corrupt", "http://bank.example.com")

    vault = get_global_credential_vault()
    vault.clear()
    await service.sync_all_to_vault()

    assert vault.binding_of("svc-corrupt") == CredentialBinding()
    assert vault.get_password("svc-corrupt") == "pw"


@pytest.mark.asyncio
async def test_deleting_a_bound_credential_signs_out_of_its_website_while_it_is_still_stored(
    sign_outs: SignOuts,
) -> None:
    service = VaultCredentialService()
    await service.save_credential(
        label="svc-signout-delete", password="pw", binding=CredentialBinding.of(origin=_BANK, desktop_app_id=None)
    )

    assert await service.delete_credential("svc-signout-delete") is True

    assert sign_outs.origins == [_BANK]
    assert sign_outs.stored_at_sign_out[0]["svc-signout-delete"] == _BANK
    assert sign_outs.swept == [_BANK]
    assert await service.get_credential("svc-signout-delete") is None
    with pytest.raises(KeyError):
        get_global_credential_vault().get_password("svc-signout-delete")


@pytest.mark.asyncio
async def test_a_failed_sign_out_keeps_a_deleted_credential_stored_and_in_the_vault(sign_outs: SignOuts) -> None:
    service = VaultCredentialService()
    binding = CredentialBinding.of(origin=_BANK, desktop_app_id=None)
    await service.save_credential(label="svc-signout-kept", password="pw", binding=binding)
    sign_outs.fail = RuntimeError("no CDP session")

    with pytest.raises(RuntimeError, match="no CDP session"):
        await service.delete_credential("svc-signout-kept")

    assert (await _stored_origins())["svc-signout-kept"] == _BANK
    assert get_global_credential_vault().binding_of("svc-signout-kept") == binding


@pytest.mark.asyncio
async def test_moving_a_credential_off_its_website_signs_that_website_out_before_the_change(
    sign_outs: SignOuts,
) -> None:
    service = VaultCredentialService()
    await service.save_credential(
        label="svc-signout-rebind", password="pw", binding=CredentialBinding.of(origin=_BANK, desktop_app_id=None)
    )

    await service.save_credential(label="svc-signout-rebind", binding=CredentialBinding.of(origin=_PORTAL, desktop_app_id=None))

    assert sign_outs.origins == [_BANK]
    assert sign_outs.stored_at_sign_out[0]["svc-signout-rebind"] == _BANK
    assert (await _stored_origins())["svc-signout-rebind"] == _PORTAL


@pytest.mark.asyncio
async def test_a_failed_sign_out_keeps_the_website_a_credential_was_moved_from(sign_outs: SignOuts) -> None:
    service = VaultCredentialService()
    await service.save_credential(
        label="svc-rebind-kept", password="pw", binding=CredentialBinding.of(origin=_BANK, desktop_app_id=None)
    )
    sign_outs.fail = RuntimeError("no CDP session")

    with pytest.raises(RuntimeError, match="no CDP session"):
        await service.save_credential(label="svc-rebind-kept", binding=CredentialBinding.of(origin=_PORTAL, desktop_app_id=None))

    assert (await _stored_origins())["svc-rebind-kept"] == _BANK


@pytest.mark.asyncio
async def test_a_binding_change_within_the_same_website_signs_nothing_out(sign_outs: SignOuts) -> None:
    service = VaultCredentialService()
    await service.save_credential(
        label="svc-same-site", password="pw", binding=CredentialBinding.of(origin=_BANK, desktop_app_id=None)
    )

    await service.save_credential(
        label="svc-same-site", binding=CredentialBinding.of(origin=_BANK, desktop_app_id="com.bank.app")
    )

    assert sign_outs.origins == []


@pytest.mark.asyncio
async def test_deleting_an_unbound_credential_signs_nothing_out(sign_outs: SignOuts) -> None:
    service = VaultCredentialService()
    await service.save_credential(label="svc-unbound-delete", password="pw")

    assert await service.delete_credential("svc-unbound-delete") is True

    assert sign_outs.origins == []
    assert sign_outs.swept == []


@pytest.mark.asyncio
async def test_deleting_a_credential_whose_stored_place_no_longer_canonicalizes_signs_nothing_out(
    sign_outs: SignOuts,
) -> None:
    """The vault never enforced such a place, so no login was made through it and nothing names a website to sign out of."""
    service = VaultCredentialService()
    await service.save_credential(
        label="svc-corrupt-delete", password="pw", binding=CredentialBinding.of(origin=_BANK, desktop_app_id=None)
    )
    await _store_origin("svc-corrupt-delete", "http://bank.example.com")

    assert await service.delete_credential("svc-corrupt-delete") is True

    assert sign_outs.origins == []
    assert await service.get_credential("svc-corrupt-delete") is None


@pytest.mark.asyncio
async def test_moving_a_credential_whose_stored_place_no_longer_canonicalizes_signs_nothing_out(
    sign_outs: SignOuts,
) -> None:
    service = VaultCredentialService()
    await service.save_credential(
        label="svc-corrupt-move", password="pw", binding=CredentialBinding.of(origin=_BANK, desktop_app_id=None)
    )
    await _store_origin("svc-corrupt-move", "http://bank.example.com")

    await service.save_credential(label="svc-corrupt-move", binding=CredentialBinding.of(origin=_PORTAL, desktop_app_id=None))

    assert sign_outs.origins == []
    assert get_global_credential_vault().binding_of("svc-corrupt-move") == CredentialBinding.of(
        origin=_PORTAL, desktop_app_id=None
    )
