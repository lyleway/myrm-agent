"""Business-layer credential source — DB-backed credential loading.

Provides the ``CredentialSource`` callback for the framework's
``resolve_credentials`` and ``create_channels`` functions. Also exposes
``is_channel_enabled`` for checking channel enablement in DB.

Sensitive credentials (identified by ``is_sensitive_config``) are stored
encrypted at rest. This module transparently decrypts them before
returning to callers.

[INPUT]
- app.database.models::UserConfig (POS: DB credential storage)
- app.database.connection::get_session (POS: async DB session factory)
- app.services.config.encryption::get_encryption_service (POS: credential decryption)

[OUTPUT]
- load_from_db: credential dict loader with transparent decryption (CredentialSource callback)
- load_many_from_db: batch credential loader sharing one DB query
- is_channel_enabled: check if a channel is enabled in DB

[POS]
Business-layer credential source. Bridges the framework's generic
credential resolution with the application's DB-backed storage.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

logger = logging.getLogger(__name__)


def _decode_config_value(config_key: str, raw: object, is_encrypted: bool) -> dict[str, object] | None:
    """Return the decrypted credential dict for one UserConfig row, or None when unreadable."""
    try:
        if is_encrypted:
            try:
                from app.services.config.encryption import get_encryption_service

                service = get_encryption_service()
            except Exception as exc:
                logger.error("%s: failed to get encryption service: %s", config_key, exc)
                return None
            if isinstance(raw, str):
                return service.decrypt(raw)
            if isinstance(raw, dict):
                cipher = raw.get("_cipher")
                if isinstance(cipher, str):
                    try:
                        return service.decrypt(cipher)
                    except Exception as exc:
                        logger.error("%s: decrypt failed: %s", config_key, exc)
                        return None
            logger.warning(
                "%s marked encrypted but value is not a cipher string, returning as-is",
                config_key,
            )

        if isinstance(raw, dict):
            cipher = raw.get("_cipher")
            if isinstance(cipher, str):
                from app.services.config.encryption import get_encryption_service

                service = get_encryption_service()
                try:
                    return service.decrypt(cipher)
                except Exception:
                    logger.warning("%s has _cipher but decryption failed", config_key)
                    return None
            logger.debug("%s credentials loaded from DB", config_key)
            return raw

        if isinstance(raw, str) and raw:
            from app.services.config.encryption import get_encryption_service, is_sensitive_config

            if is_sensitive_config(config_key):
                service = get_encryption_service()
                try:
                    return service.decrypt(raw)
                except Exception:
                    logger.warning(
                        "%s: is_encrypted=False but value is non-dict str; decryption failed",
                        config_key,
                    )
            return None

        return None
    except Exception:
        return None


async def load_many_from_db(config_keys: Iterable[str]) -> dict[str, dict[str, object]]:
    """Load and decrypt several credential rows in a single DB query."""
    keys = sorted(set(config_keys))
    if not keys:
        return {}
    try:
        from sqlalchemy import select

        from app.database.connection import get_session
        from app.database.models import UserConfig

        async with get_session() as session:
            result = await session.execute(select(UserConfig).where(UserConfig.config_key.in_(keys)))
            rows = result.scalars().all()

        loaded: dict[str, dict[str, object]] = {}
        for config in rows:
            decoded = _decode_config_value(config.config_key, config.config_value, bool(config.is_encrypted))
            if decoded is not None:
                loaded[config.config_key] = decoded
        return loaded
    except Exception:
        return {}


async def load_from_db(config_key: str) -> dict[str, object] | None:
    """Load credential dict from UserConfig DB, decrypting if needed.

    This function matches the ``CredentialSource`` signature from the
    framework layer and can be passed directly to ``resolve_credentials``
    or ``create_channels``.

    Returns ``None`` on any failure (missing user, no DB record, import error).
    """
    try:
        from sqlalchemy import select

        from app.database.connection import get_session
        from app.database.models import UserConfig

        async with get_session() as session:
            result = await session.execute(
                select(UserConfig).where(
                    UserConfig.config_key == config_key,
                )
            )
            config = result.scalar_one_or_none()

        if config is None:
            return None
        return _decode_config_value(config_key, config.config_value, bool(config.is_encrypted))
    except Exception:
        return None


async def is_channel_enabled(config_key: str) -> bool:
    """Check whether a configured channel is enabled."""
    db_creds = await load_from_db(config_key)
    if db_creds is None:
        return False
    return db_creds.get("enabled", True) is not False
