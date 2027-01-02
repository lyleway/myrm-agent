"""Pydantic schemas for remote-access API endpoints.

[POS]
Request/response models used by ``router.py``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.remote_access.pairing import (
    BROWSER_TAKEOVER_PURPOSE,
    MOBILE_HUB_CONTROL_PURPOSE,
    MOBILE_HUB_LIST_PURPOSE,
)

PAIRING_PURPOSES = {
    MOBILE_HUB_LIST_PURPOSE,
    MOBILE_HUB_CONTROL_PURPOSE,
    BROWSER_TAKEOVER_PURPOSE,
}


class PairingTokenRequest(BaseModel):
    chat_id: str | None = Field(default=None, min_length=1, max_length=128)
    purpose: str = Field(default=MOBILE_HUB_LIST_PURPOSE, min_length=1, max_length=64)


class PairingTokenResponse(BaseModel):
    token: str
    mobile_path: str
    mobile_url: str | None = None


class E2EEHelloRequest(BaseModel):
    type: str = Field(default="e2ee_hello", min_length=1, max_length=32)
    # A browser of the previous protocol sends neither field and is told to upgrade.
    version: int | None = Field(default=None, ge=0, le=1000)
    msg: str | None = Field(default=None, min_length=16, max_length=1024)


class TunnelStartRequest(BaseModel):
    local_port: int | None = Field(default=None, ge=1, le=65535)


class RelayConfigureRequest(BaseModel):
    """Omitted fields keep their saved value; a first save needs both the address and the token."""

    base_url: str | None = Field(default=None, max_length=512)
    token: str | None = Field(default=None, max_length=512)
    enabled: bool | None = None


class MobileSpawnRequest(BaseModel):
    agent_id: str = Field(..., min_length=1, max_length=128)
    project_id: str | None = Field(default=None, max_length=128)
    initial_message: str = Field(..., min_length=1, max_length=10000)


class NodeEventRequest(BaseModel):
    source: str = Field(..., min_length=1, max_length=200)
    event_type: str = Field(..., min_length=1, max_length=200)
    payload: dict[str, object] = Field(default_factory=dict)


MobilePushTransportName = Literal["apns", "fcm"]


class MobilePushRegisterRequest(BaseModel):
    """Register one paired device's APNs or FCM token; hostId, when sent, must name this host."""

    model_config = ConfigDict(populate_by_name=True)

    device_id: str = Field(..., alias="deviceId", pattern=r"^[A-Za-z0-9._:-]{1,128}$")
    transport: MobilePushTransportName
    token: str = Field(..., min_length=1, max_length=4096)
    host_id: str | None = Field(default=None, alias="hostId", pattern=r"^[A-Za-z0-9_-]{1,64}$")

    @field_validator("transport", mode="before")
    @classmethod
    def normalize_transport(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("token")
    @classmethod
    def token_has_no_whitespace(cls, value: str) -> str:
        if any(char.isspace() or not char.isprintable() for char in value):
            raise ValueError("token must be one printable push token")
        return value


class MobilePushUnregisterRequest(BaseModel):
    """Unregister a paired device's native push token from this host (optionally one transport only)."""

    model_config = ConfigDict(populate_by_name=True)

    device_id: str = Field(..., alias="deviceId", pattern=r"^[A-Za-z0-9._:-]{1,128}$")
    transport: MobilePushTransportName | None = None
    host_id: str | None = Field(default=None, alias="hostId", pattern=r"^[A-Za-z0-9_-]{1,64}$")

    @field_validator("transport", mode="before")
    @classmethod
    def normalize_transport(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value
