"""Service for managing Vault Credentials."""

import logging
import uuid
from typing import Sequence

from myrm_agent_harness.api.security import CredentialBinding
from myrm_agent_harness.core.security.credential_vault import get_global_credential_vault
from myrm_agent_harness.utils.crypto.config_crypto import ConfigCrypto
from sqlalchemy import select

from app.config.browser import running_browser_pool
from app.core.security import MasterKeyProvider
from app.core.security.browser_vault import all_session_vaults
from app.database.connection import get_session
from app.database.models import VaultCredential

logger = logging.getLogger(__name__)


def _vault_binding(cred: VaultCredential) -> CredentialBinding:
    """The binding the vault enforces for a stored credential.

    A stored place that no longer canonicalizes leaves the credential unbound, so it is never filled.
    """
    try:
        return CredentialBinding.of(origin=cred.origin, desktop_app_id=cred.desktop_app_id)
    except ValueError as e:
        logger.error(f"Stored fill binding for label '{cred.label}' is not usable, leaving it unbound: {e}")
        return CredentialBinding()


async def _sign_out_of_origin(origin: str) -> None:
    """Sign the browsers and the saved sessions out of *origin*, which a credential bound to it is leaving.

    The live contexts of this process's pool are cleared first. A context that cannot be cleared raises before any
    saved session is touched, so the caller keeps the credential and a retry repeats the whole sign-out.
    """
    # The browser session package loads the whole browser stack, so the sign-out imports it when it runs, not at startup.
    from myrm_agent_harness.api.security import delete_saved_sessions_of, sign_out_of_contexts

    pool = await running_browser_pool()
    contexts = pool.held_contexts() if pool is not None else []
    await sign_out_of_contexts(contexts, origin)

    removed = 0
    for vault in all_session_vaults():
        removed += len(await delete_saved_sessions_of(vault, origin))
    logger.info(f"Signed out of {origin}: {len(contexts)} live contexts, {removed} saved sessions removed")


class VaultCredentialService:
    """Service for managing Vault Credentials in SQLite and syncing to Harness."""

    def __init__(self, master_key: str | None = None):
        self.master_key = master_key or MasterKeyProvider.get_master_key()
        self._key = ConfigCrypto.derive_key(self.master_key)

    async def list_credentials(self) -> Sequence[VaultCredential]:
        """List all credentials (without decrypting secrets)."""
        async with get_session() as db:
            result = await db.execute(select(VaultCredential))
            return result.scalars().all()

    async def get_credential(self, label: str) -> VaultCredential | None:
        """Get a specific credential."""
        async with get_session() as db:
            result = await db.execute(select(VaultCredential).where(VaultCredential.label == label))
            return result.scalar_one_or_none()

    async def save_credential(
        self,
        label: str,
        password: str | None = None,
        totp_seed: str | None = None,
        description: str | None = None,
        binding: CredentialBinding | None = None,
    ) -> VaultCredential:
        """Save a credential and sync it to the global vault.

        A None binding keeps the stored one; a new credential starts unbound. An unbound credential is never filled.
        A binding that moves the credential off its website signs the browsers out of that website before it is saved.
        """
        encrypted_password = None
        if password:
            try:
                encrypted_password = ConfigCrypto.encrypt_value({"value": password}, self._key)
            except Exception as e:
                logger.error(f"Failed to encrypt password for label '{label}': {e}")
                raise

        encrypted_totp_seed = None
        if totp_seed:
            try:
                encrypted_totp_seed = ConfigCrypto.encrypt_value({"value": totp_seed}, self._key)
            except Exception as e:
                logger.error(f"Failed to encrypt TOTP seed for label '{label}': {e}")
                raise

        if binding is not None:
            await self._sign_out_if_rebound(label, binding)

        async with get_session() as db:
            result = await db.execute(select(VaultCredential).where(VaultCredential.label == label))
            cred = result.scalar_one_or_none()

            if cred:
                if password is not None:
                    cred.encrypted_password = encrypted_password
                if totp_seed is not None:
                    cred.encrypted_totp_seed = encrypted_totp_seed
                if description is not None:
                    cred.description = description
                if binding is not None:
                    cred.origin = binding.origin
                    cred.desktop_app_id = binding.desktop_app_id
            else:
                place = binding if binding is not None else CredentialBinding()
                cred = VaultCredential(
                    id=uuid.uuid4().hex,
                    label=label,
                    encrypted_password=encrypted_password,
                    encrypted_totp_seed=encrypted_totp_seed,
                    description=description,
                    origin=place.origin,
                    desktop_app_id=place.desktop_app_id,
                )
                db.add(cred)

            await db.commit()
            await db.refresh(cred)

        # Sync to global vault using persisted secrets (partial updates must not wipe in-memory values)
        sync_password = password
        sync_totp = totp_seed
        if sync_password is None and cred.encrypted_password:
            sync_password = str(ConfigCrypto.decrypt_value(cred.encrypted_password, self._key)["value"])
        if sync_totp is None and cred.encrypted_totp_seed:
            sync_totp = str(ConfigCrypto.decrypt_value(cred.encrypted_totp_seed, self._key)["value"])

        vault = get_global_credential_vault()
        vault.add_credential(label=label, binding=_vault_binding(cred), password=sync_password, totp_seed=sync_totp)

        return cred

    async def _sign_out_if_rebound(self, label: str, binding: CredentialBinding) -> None:
        """Sign out of the website a stored credential is bound to when *binding* moves it to another place."""
        stored = await self.get_credential(label)
        if stored is None:
            return
        old_origin = _vault_binding(stored).origin
        if old_origin is not None and old_origin != binding.origin:
            await _sign_out_of_origin(old_origin)

    async def delete_credential(self, label: str) -> bool:
        """Delete a credential, signing out of its website first so no login outlives the binding.

        A sign-out that fails raises before anything is deleted, so the credential stays and the delete can be retried.
        """
        stored = await self.get_credential(label)
        if stored is None:
            return False
        origin = _vault_binding(stored).origin
        if origin is not None:
            await _sign_out_of_origin(origin)

        async with get_session() as db:
            result = await db.execute(select(VaultCredential).where(VaultCredential.label == label))
            cred = result.scalar_one_or_none()
            if cred is None:
                return False
            await db.delete(cred)
            await db.commit()

        get_global_credential_vault().remove_credential(label)
        return True

    async def sync_all_to_vault(self) -> None:
        """Load all credentials from SQLite, decrypt them, and populate the global vault.
        Should be called on server startup.
        """
        vault = get_global_credential_vault()
        vault.clear()

        creds = await self.list_credentials()
        for cred in creds:
            password = None
            if cred.encrypted_password:
                try:
                    password = str(ConfigCrypto.decrypt_value(cred.encrypted_password, self._key)["value"])
                except Exception as e:
                    logger.error(f"Failed to decrypt password for label '{cred.label}': {e}")

            totp_seed = None
            if cred.encrypted_totp_seed:
                try:
                    totp_seed = str(ConfigCrypto.decrypt_value(cred.encrypted_totp_seed, self._key)["value"])
                except Exception as e:
                    logger.error(f"Failed to decrypt TOTP seed for label '{cred.label}': {e}")

            vault.add_credential(label=cred.label, binding=_vault_binding(cred), password=password, totp_seed=totp_seed)

        logger.info(f"Synced {len(creds)} credentials to the global CredentialVault.")
