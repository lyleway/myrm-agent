"""Vault Credentials CRUD API."""

import logging

from fastapi import APIRouter, HTTPException, status
from myrm_agent_harness.api.security import CredentialBinding, SignOutBlockedError
from pydantic import BaseModel

from app.database.models.vault_credential import VaultCredential
from app.services.security.vault_credential_service import VaultCredentialService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/vault-credentials", tags=["security", "vault"])


class VaultCredentialCreate(BaseModel):
    """A credential left unbound is stored but never filled, until an origin or desktop app is set."""

    label: str
    password: str | None = None
    totp_seed: str | None = None
    description: str | None = None
    origin: str | None = None
    desktop_app_id: str | None = None


class VaultCredentialUpdate(BaseModel):
    """A place left out of the request keeps its stored value; null or blank clears it."""

    password: str | None = None
    totp_seed: str | None = None
    description: str | None = None
    origin: str | None = None
    desktop_app_id: str | None = None


class VaultCredentialResponse(BaseModel):
    id: str
    label: str
    description: str | None = None
    origin: str | None = None
    desktop_app_id: str | None = None
    has_password: bool
    has_totp_seed: bool

    @classmethod
    def from_orm(cls, cred: VaultCredential) -> "VaultCredentialResponse":
        return cls(
            id=cred.id,
            label=cred.label,
            description=cred.description,
            origin=cred.origin,
            desktop_app_id=cred.desktop_app_id,
            has_password=bool(cred.encrypted_password),
            has_totp_seed=bool(cred.encrypted_totp_seed),
        )


def _requested_binding(
    req: VaultCredentialCreate | VaultCredentialUpdate, current: VaultCredential | None
) -> CredentialBinding | None:
    """The binding a request sets, or None when it names neither place and the stored binding stays.

    A place the request omits keeps its stored value, so a partial update never unbinds the other place.
    """
    provided = req.model_fields_set
    if "origin" not in provided and "desktop_app_id" not in provided:
        return None
    origin = req.origin if "origin" in provided else (current.origin if current else None)
    desktop_app_id = req.desktop_app_id if "desktop_app_id" in provided else (current.desktop_app_id if current else None)
    try:
        return CredentialBinding.of(origin=origin, desktop_app_id=desktop_app_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.get("", response_model=list[VaultCredentialResponse])
async def list_credentials() -> list[VaultCredentialResponse]:
    """List all vault credentials (metadata only, secrets are not returned)."""
    try:
        service = VaultCredentialService()
        creds = await service.list_credentials()
        return [VaultCredentialResponse.from_orm(c) for c in creds]
    except Exception as e:
        logger.error(f"Failed to list vault credentials: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to list vault credentials") from e


@router.post("", response_model=VaultCredentialResponse, status_code=status.HTTP_201_CREATED)
async def create_credential(req: VaultCredentialCreate) -> VaultCredentialResponse:
    """Create a new vault credential."""
    if not req.password and not req.totp_seed:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Must provide either password or totp_seed.")

    binding = _requested_binding(req, None)
    try:
        service = VaultCredentialService()
        existing = await service.get_credential(req.label)
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=f"Credential with label '{req.label}' already exists."
            )

        cred = await service.save_credential(
            label=req.label,
            password=req.password,
            totp_seed=req.totp_seed,
            description=req.description,
            binding=binding,
        )
        return VaultCredentialResponse.from_orm(cred)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create vault credential: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to create vault credential") from e


@router.put("/{label}", response_model=VaultCredentialResponse)
async def update_credential(label: str, req: VaultCredentialUpdate) -> VaultCredentialResponse:
    """Update an existing vault credential."""
    try:
        service = VaultCredentialService()
        existing = await service.get_credential(label)
        if not existing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Credential '{label}' not found.")

        cred = await service.save_credential(
            label=label,
            password=req.password,
            totp_seed=req.totp_seed,
            description=req.description,
            binding=_requested_binding(req, existing),
        )
        return VaultCredentialResponse.from_orm(cred)
    except HTTPException:
        raise
    except SignOutBlockedError as e:
        logger.warning(f"Vault credential '{label}' was not rebound: {e}")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e)) from e
    except Exception as e:
        logger.error(f"Failed to update vault credential '{label}': {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update vault credential") from e


@router.delete("/{label}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_credential(label: str) -> None:
    """Delete a vault credential."""
    try:
        service = VaultCredentialService()
        deleted = await service.delete_credential(label)
        if not deleted:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Credential '{label}' not found.")
    except HTTPException:
        raise
    except SignOutBlockedError as e:
        logger.warning(f"Vault credential '{label}' was not deleted: {e}")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e)) from e
    except Exception as e:
        logger.error(f"Failed to delete vault credential '{label}': {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to delete vault credential") from e
