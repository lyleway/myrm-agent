"""Native mobile push device registry and plaintext-free outer payload contract.

[INPUT]
- app.config.settings::settings.database.state_dir (POS: per-installation state root that anchors this host's identity)
- app.core.security.auth.connection_registry::CredentialClass (POS: credential provenance a revocation cascades through)
- app.database.models::MobilePushDevice (POS: host/device/transport-scoped token rows)

[OUTPUT]
- MobilePushTransport / MobilePushType: closed wire vocabularies for APNs/FCM tokens and outer push types
- current_host_id: stable identity of this installation's state directory
- build_mobile_push_payload: outer push payload carrying only type, chatId (null when absent) and the sealed envelope
- MobilePushDeviceService: register/unregister/list device tokens, cascade removal and delivery payloads
- get_mobile_push_device_service: process singleton accessor

[POS]
Native push boundary shared by the mobile remote API and revocation exit. Registrations are isolated by host and device,
file under the admitting credential class so revoking it removes them, and never log or echo the raw device token. Every
outer payload is built here with only a type, a chatId (null when absent) and a ciphertext envelope: titles, bodies,
approvals and prompts never enter the transport-visible payload.
"""

from __future__ import annotations

import base64
import os
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from sqlalchemy import delete, select, update

from app.config.settings import settings
from app.core.security.auth.connection_registry import CredentialClass

_HOST_ID_FILE = Path("mobile_push") / "host_id"
_HOST_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")
_DEVICE_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_CHAT_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_ENVELOPE_PATTERN = re.compile(r"^[A-Za-z0-9_+/=-]+$")
_MAX_ENVELOPE_CHARS = 16384


class MobilePushTransport(StrEnum):
    """Native push services a paired device can register a token with."""

    APNS = "apns"
    FCM = "fcm"


class MobilePushType(StrEnum):
    """Outer notification type; the detailed content lives only in the sealed envelope."""

    APPROVAL_REQUEST = "approval_request"
    TURN_COMPLETE = "turn_complete"
    TURN_FAILED = "turn_failed"
    MESSAGE = "message"
    BACKGROUND_TASK = "background_task"
    SYSTEM = "system"


@dataclass(frozen=True, slots=True)
class MobilePushDeviceRecord:
    """One registered device token, isolated by host, device and transport."""

    host_id: str
    device_id: str
    transport: MobilePushTransport
    token: str
    credential_class: str | None


@dataclass(frozen=True, slots=True)
class MobilePushDelivery:
    """One delivery target with the outer payload; the token never appears inside the payload."""

    device_id: str
    transport: MobilePushTransport
    token: str
    payload: dict[str, str | None]


def current_host_id() -> str:
    """Stable per-state-directory host identity; generated on first use and shared across restarts."""
    path = Path(settings.database.state_dir) / _HOST_ID_FILE
    try:
        value = path.read_text(encoding="ascii").strip()
        if _HOST_ID_PATTERN.fullmatch(value):
            return value
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    value = uuid.uuid4().hex
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        existing = path.read_text(encoding="ascii").strip()
        if _HOST_ID_PATTERN.fullmatch(existing):
            return existing
        value = uuid.uuid4().hex
        path.write_text(value, encoding="ascii")
        return value
    with os.fdopen(fd, "w", encoding="ascii") as handle:
        handle.write(value)
    return value


def _sealed_envelope(envelope: str | bytes) -> str:
    if isinstance(envelope, bytes):
        if not envelope:
            raise ValueError("envelope must not be empty")
        encoded = base64.urlsafe_b64encode(envelope).decode("ascii").rstrip("=")
        if len(encoded) > _MAX_ENVELOPE_CHARS:
            raise ValueError("envelope is too large")
        return encoded
    if not isinstance(envelope, str) or not envelope or len(envelope) > _MAX_ENVELOPE_CHARS:
        raise ValueError("envelope must be a non-empty sealed ciphertext")
    if _ENVELOPE_PATTERN.fullmatch(envelope) is None:
        raise ValueError("envelope must be a base64url ciphertext with no plaintext whitespace")
    return envelope


def build_mobile_push_payload(
    *,
    push_type: MobilePushType | str,
    chat_id: str | None = None,
    envelope: str | bytes,
) -> dict[str, str | None]:
    """Build the transport-visible outer payload: only type, chatId and the sealed envelope.

    The builder accepts no title, body, prompt, approval or preview field, so sensitive text cannot be placed in the
    outer notification that APNs/FCM (or an OS fallback) may display before the client decrypts the envelope.
    """
    try:
        kind = MobilePushType(str(push_type).strip().lower())
    except ValueError as exc:
        raise ValueError("unsupported mobile push type") from exc
    if chat_id is not None and (not isinstance(chat_id, str) or _CHAT_ID_PATTERN.fullmatch(chat_id) is None):
        raise ValueError("chat_id is not a valid identifier")
    return {
        "type": kind.value,
        "chatId": chat_id,
        "envelope": _sealed_envelope(envelope),
    }


def _transport(value: MobilePushTransport | str) -> MobilePushTransport:
    try:
        return MobilePushTransport(str(value).strip().lower())
    except ValueError as exc:
        raise ValueError("unsupported mobile push transport") from exc


class MobilePushDeviceService:
    """Database-backed registry of paired devices' native push tokens."""

    async def register_device(
        self,
        *,
        host_id: str,
        device_id: str,
        transport: MobilePushTransport | str,
        token: str,
        credential_class: CredentialClass | None,
    ) -> MobilePushDeviceRecord:
        """Register or update one host/device/transport token, filed under the admitting credential class."""
        if _HOST_ID_PATTERN.fullmatch(host_id) is None:
            raise ValueError("host_id is not a host identity")
        if _DEVICE_ID_PATTERN.fullmatch(device_id) is None:
            raise ValueError("device_id is not a valid device identifier")
        if not token or len(token) > 4096 or any(char.isspace() or not char.isprintable() for char in token):
            raise ValueError("token is not a valid push token")
        kind = _transport(transport)
        provenance = credential_class.value if credential_class is not None else None
        now = datetime.now(UTC)

        from app.database.connection import get_session
        from app.database.models import MobilePushDevice

        async with get_session() as session:
            key = (
                MobilePushDevice.host_id == host_id,
                MobilePushDevice.device_id == device_id,
                MobilePushDevice.transport == kind.value,
            )
            existing = (await session.execute(select(MobilePushDevice).where(*key))).scalar_one_or_none()
            if existing is not None:
                await session.execute(
                    update(MobilePushDevice).where(*key).values(token=token, credential_class=provenance, updated_at=now)
                )
            else:
                session.add(
                    MobilePushDevice(
                        host_id=host_id,
                        device_id=device_id,
                        transport=kind.value,
                        token=token,
                        credential_class=provenance,
                        created_at=now,
                        updated_at=now,
                    )
                )
            await session.commit()
        return MobilePushDeviceRecord(
            host_id=host_id,
            device_id=device_id,
            transport=kind,
            token=token,
            credential_class=provenance,
        )

    async def unregister_device(
        self,
        *,
        host_id: str,
        device_id: str,
        transport: MobilePushTransport | str | None = None,
    ) -> int:
        """Remove this host and device's registrations (optionally one transport); return how many rows went."""
        from app.database.connection import get_session
        from app.database.models import MobilePushDevice

        conditions = [MobilePushDevice.host_id == host_id, MobilePushDevice.device_id == device_id]
        if transport is not None:
            conditions.append(MobilePushDevice.transport == _transport(transport).value)
        async with get_session() as session:
            result = await session.execute(delete(MobilePushDevice).where(*conditions))
            await session.commit()
        return int(getattr(result, "rowcount", 0) or 0)

    async def list_devices(
        self,
        *,
        host_id: str,
        device_id: str | None = None,
        transport: MobilePushTransport | str | None = None,
    ) -> list[MobilePushDeviceRecord]:
        """Read this host's registrations, optionally narrowed to one device or transport."""
        from app.database.connection import get_session
        from app.database.models import MobilePushDevice

        conditions = [MobilePushDevice.host_id == host_id]
        if device_id is not None:
            conditions.append(MobilePushDevice.device_id == device_id)
        if transport is not None:
            conditions.append(MobilePushDevice.transport == _transport(transport).value)
        async with get_session() as session:
            rows = (
                (await session.execute(select(MobilePushDevice).where(*conditions).order_by(MobilePushDevice.device_id)))
                .scalars()
                .all()
            )
        return [
            MobilePushDeviceRecord(
                host_id=row.host_id,
                device_id=row.device_id,
                transport=_transport(row.transport),
                token=row.token,
                credential_class=row.credential_class,
            )
            for row in rows
        ]

    async def remove_by_credential_class(
        self,
        classes: Iterable[CredentialClass],
        *,
        host_id: str | None = None,
    ) -> int:
        """Remove registrations filed under the revoked credential classes for this host; return how many rows went."""
        values = [credential_class.value for credential_class in classes]
        if not values:
            return 0
        from app.database.connection import get_session
        from app.database.models import MobilePushDevice

        target_host = host_id or current_host_id()
        async with get_session() as session:
            result = await session.execute(
                delete(MobilePushDevice).where(
                    MobilePushDevice.host_id == target_host,
                    MobilePushDevice.credential_class.in_(values),
                )
            )
            await session.commit()
        return int(getattr(result, "rowcount", 0) or 0)

    async def delivery_payloads(
        self,
        *,
        host_id: str,
        push_type: MobilePushType | str,
        chat_id: str | None = None,
        envelope: str | bytes,
    ) -> list[MobilePushDelivery]:
        """Pair each registered device on this host with the same plaintext-free outer payload."""
        payload = build_mobile_push_payload(push_type=push_type, chat_id=chat_id, envelope=envelope)
        devices = await self.list_devices(host_id=host_id)
        return [
            MobilePushDelivery(
                device_id=device.device_id,
                transport=device.transport,
                token=device.token,
                payload=dict(payload),
            )
            for device in devices
        ]


_service: MobilePushDeviceService | None = None


def get_mobile_push_device_service() -> MobilePushDeviceService:
    """Process-wide registry accessor."""
    global _service  # noqa: PLW0603
    if _service is None:
        _service = MobilePushDeviceService()
    return _service


__all__ = [
    "MobilePushDelivery",
    "MobilePushDeviceRecord",
    "MobilePushDeviceService",
    "MobilePushTransport",
    "MobilePushType",
    "build_mobile_push_payload",
    "current_host_id",
    "get_mobile_push_device_service",
]
