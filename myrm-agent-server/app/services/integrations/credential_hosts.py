"""The hosts a stored credential may be presented to.

[INPUT]
- app.services.agent.oauth_refresher::GOOGLE_WORKSPACE_ISSUER (POS: issuer key of the Google Workspace connection; imported inside the function, the refresher imports this module)
- app.services.agent.session_credential_assembler::XAI_ISSUER (POS: issuer key of the xAI connection; imported inside the function, the assembler imports this module)

[OUTPUT]
- credential_allowed_hosts: the ``allowed_hosts`` an EphemeralUserCredential of an issuer is built with
- normalize_allowed_hosts: validated lowercase spelling of hosts a person declared for a credential

[POS]
Server half of the OpenAPI credential binding. The harness hands a user credential to an OpenAPI service only on an
HTTPS host the credential lists, so every place that builds an EphemeralUserCredential asks here which hosts its token
belongs to: the API hosts of the integrations the server owns (Google Workspace, xAI, the channel platforms) and the
hosts a person bound to a token they saved themselves. An issuer with neither is bound to no host.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

_GOOGLE_API_HOSTS = frozenset({"*.googleapis.com"})
_CHANNEL_API_HOSTS: Mapping[str, frozenset[str]] = {
    "feishu": frozenset({"open.feishu.cn", "open.larksuite.com"}),
    "dingtalk": frozenset({"api.dingtalk.com", "oapi.dingtalk.com"}),
}
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
# A host name of at least two labels, optionally ``*.`` for its subdomains: a bare top-level domain is no binding.
_HOST = re.compile(rf"(?:\*\.)?(?:{_LABEL}\.)+{_LABEL}")
_MAX_HOST_LENGTH = 253


def normalize_allowed_hosts(hosts: Iterable[str]) -> frozenset[str]:
    """The lowercase spelling of *hosts*.

    Raises:
        ValueError: An entry is not a host name of two or more labels, or ``*.`` followed by one.
            An internationalized name must be given in its ``xn--`` spelling.
    """
    normalized = {host.strip().lower() for host in hosts}
    invalid = sorted(host for host in normalized if len(host) > _MAX_HOST_LENGTH or not _HOST.fullmatch(host))
    if invalid:
        raise ValueError(f"Invalid host name in allowed_hosts: {', '.join(repr(host) for host in invalid)}")
    return frozenset(normalized)


def _url_host(url: object) -> frozenset[str]:
    """The ASCII spelling of the host *url* names; empty when it names none."""
    try:
        host = urlsplit(url).hostname if isinstance(url, str) else None
        return frozenset({host.rstrip(".").encode("idna").decode("ascii")}) if host else frozenset()
    except (ValueError, UnicodeError):
        return frozenset()


def _declared_hosts(entry: Mapping[str, object]) -> frozenset[str]:
    """The hosts a person bound to the stored entry; an unreadable declaration binds nothing."""
    declared = entry.get("allowed_hosts")
    if not isinstance(declared, list):
        return frozenset()
    try:
        return normalize_allowed_hosts(str(host) for host in declared)
    except ValueError as exc:
        logger.warning("Ignoring the allowed_hosts of a stored credential: %s", exc)
        return frozenset()


def credential_allowed_hosts(issuer: str, entry: Mapping[str, object]) -> frozenset[str]:
    """The hosts the credential of *issuer*, stored as *entry*, may be presented to."""
    from app.services.agent.oauth_refresher import GOOGLE_WORKSPACE_ISSUER
    from app.services.agent.session_credential_assembler import XAI_ISSUER

    if issuer == GOOGLE_WORKSPACE_ISSUER:
        owned = _GOOGLE_API_HOSTS
    elif issuer == XAI_ISSUER:
        owned = _url_host(entry.get("base_url"))
    else:
        owned = _CHANNEL_API_HOSTS.get(issuer, frozenset())
    return owned | _declared_hosts(entry)
