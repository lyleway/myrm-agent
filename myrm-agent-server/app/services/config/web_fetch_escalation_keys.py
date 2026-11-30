"""Rewrite stored web fetch escalation settings that are keyed by field name, so the settings page can read them.

A row keyed by field name (``jina_api_key``, ``session_cap`` and, inside ``firecrawl``, ``inherit_from_search``,
``api_base`` and ``network_isolation_confirmed``) shows empty on the settings page, which reads and writes the aliases
(``jinaApiKey``, ``sessionCap``, ``inheritFromSearch``, ``apiBase`` and ``networkIsolationConfirmed``), and the page's
next edit saves the empty values over the stored ones. The row is rewritten under the aliases with every value kept.

[INPUT]
- app.schemas.config::WebFetchEscalationConfigValue
- app.services.config.service::config_service

[OUTPUT]
- migrate_web_fetch_escalation_keys: rewrite the stored row when it is not keyed by the aliases

[POS]
Startup migration. Idempotent: a row already keyed by the aliases is not written. A row sealed under a lost key stays
untouched so the user can still restore it, and so does a row the model rejects.
"""

from __future__ import annotations

import logging

from pydantic import ValidationError

from app.schemas.config import WebFetchEscalationConfigValue
from app.services.config.service import config_service

logger = logging.getLogger(__name__)

_CONFIG_KEY = "webFetchEscalation"
_MIGRATION_DEVICE = "web-fetch-escalation-keys"


async def migrate_web_fetch_escalation_keys() -> bool:
    """Rewrite the stored settings under the aliases; True when the row was written."""
    record = await config_service.get(_CONFIG_KEY)
    if record is None:
        return False
    if record.unreadable:
        logger.warning("Skipping web fetch escalation key migration: the stored row cannot be decrypted with the current key")
        return False
    try:
        by_alias = WebFetchEscalationConfigValue.model_validate(record.value).model_dump(by_alias=True)
    except ValidationError as exc:
        logger.warning("Skipping web fetch escalation key migration: the stored row is invalid: %s", exc)
        return False
    if by_alias == record.value:
        return False
    await config_service.set(
        config_key=_CONFIG_KEY,
        value=by_alias,
        device_id=_MIGRATION_DEVICE,
        expected_version=record.version,
    )
    logger.info("Moved stored '%s' settings under the names the settings page reads", _CONFIG_KEY)
    return True
