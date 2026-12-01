"""MCP secret-aware authentication provider.

Resolves ``{{secret:KEY_NAME}}`` references in MCP HTTP headers from the agent's encrypted secret store
(``DatabaseSecretBackend``).

Implements the harness ``MCPAuthProvider`` protocol. The harness asks for the headers as the requests of a pooled session
go out, so a secret that is rotated or created reaches the next request without a reconnect. A header whose secret does
not exist is left out of the answer: the server never receives a placeholder or a half-filled value. The provider names
the agent whose secrets it reads (``credential_owner``), so the pool never lets one agent's session present another's.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

    from app.services.agent.backends.secret_backend import DatabaseSecretBackend

logger = logging.getLogger(__name__)

_SECRET_REF_PATTERN = re.compile(r"\{\{secret:([^}]+)\}\}")


def _fill(template: str, secrets: dict[str, str]) -> str:
    """Replace every reference with its secret in one pass, so a secret's own text is never scanned for references."""
    return _SECRET_REF_PATTERN.sub(lambda ref: secrets[ref.group(1)], template)


class MCPSecretAuthProvider:
    """Resolve ``{{secret:KEY}}`` references in MCP header values.

    One instance serves one server: it holds that server's header templates and the secret store, and reads the
    secrets on every ask, so it keeps no secret value between asks.
    """

    def __init__(
        self,
        header_templates: dict[str, str],
        secret_store: DatabaseSecretBackend,
        agent_id: str,
    ) -> None:
        self._header_templates = header_templates
        self._secret_store = secret_store
        self._agent_id = agent_id
        self._missing: frozenset[tuple[str, str]] = frozenset()

    @property
    def credential_owner(self) -> str:
        """The agent whose secrets this provider reads: the pool keeps its session apart from every other agent's."""
        return self._agent_id

    async def get_auth_headers(self, server_name: str, server_url: str) -> dict[str, str]:
        """Return the headers whose ``{{secret:KEY}}`` references all resolve; the others are left out."""
        resolved: dict[str, str] = {}
        missing: set[tuple[str, str]] = set()
        for header_name, template in self._header_templates.items():
            found, absent = await self._read(dict.fromkeys(_SECRET_REF_PATTERN.findall(template)))
            if absent:
                missing.update((header_name, key_name) for key_name in absent)
            else:
                resolved[header_name] = _fill(template, found)
        self._report_missing(server_name, frozenset(missing))
        return resolved

    async def _read(self, key_names: Iterable[str]) -> tuple[dict[str, str], list[str]]:
        """Read the secrets; returns those found and the names of those that do not exist."""
        found: dict[str, str] = {}
        absent: list[str] = []
        for key_name in key_names:
            value = await self._secret_store.get_secret(self._agent_id, key_name)
            if value is None:
                absent.append(key_name)
            else:
                found[key_name] = value
        return found, absent

    def _report_missing(self, server_name: str, missing: frozenset[tuple[str, str]]) -> None:
        """Warn about a missing secret when it goes missing, not on every ask; its recovery re-arms the warning."""
        for header_name, key_name in sorted(missing - self._missing):
            logger.warning(
                "MCP '%s': header '%s' references secret '%s' which does not exist for agent %s; "
                "the header is not sent until the secret exists",
                server_name,
                header_name,
                key_name,
                self._agent_id,
            )
        self._missing = missing
