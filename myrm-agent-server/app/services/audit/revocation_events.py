"""Surface credential revocations in the server log and the auth audit trail.

[INPUT]
- app.core.security.auth.connection_registry::CredentialClass (POS: the classes a revocation named)
- app.middleware.auth_audit (POS: auth audit JSONL writer, ``SESSION_REVOKED`` event type)
- app.platform_utils.deployment_capabilities (POS: whether this deployment keeps an auth audit trail)

[OUTPUT]
- RevocationReason: what triggered a revocation
- report_revocation: record that credentials were just revoked

[POS]
A revocation signs every phone and browser of the named classes out at once, so the owner needs a record of when and
why. It is reported once, after the live connections were closed: always as an INFO line, and as a ``session_revoked``
auth audit event where the deployment audits auth (sandbox and remote WebUI, the same switch as lockouts; local
loopback has no one to read it). Only the reason, the classes, how many connections were closed and the client address
that triggered it are recorded, never a key or a token.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Literal

from app.core.security.auth.connection_registry import CredentialClass
from app.middleware.auth_audit import AuthEventType, log_auth_event
from app.platform_utils.deployment_capabilities import get_deployment_capabilities

logger = logging.getLogger(__name__)

RevocationReason = Literal["change_password", "protection_enabled"]


def report_revocation(reason: RevocationReason, *, client: str, classes: Iterable[CredentialClass], closed: int) -> None:
    """Record that *classes* were revoked because of *reason* and that *closed* live connections were cut by it."""
    names = sorted(credential_class.value for credential_class in classes)
    logger.info("Credentials revoked: reason=%s classes=%s closed=%d client=%s", reason, ",".join(names), closed, client)
    if not get_deployment_capabilities().enables_auth_audit:
        return
    log_auth_event(AuthEventType.SESSION_REVOKED, client, metadata={"reason": reason, "classes": names, "closed": closed})
