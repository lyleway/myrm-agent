"""Whose credentials an MCP auth provider presents to its server.

[INPUT]
- (none) (POS: a leaf of the MCP toolkit; it reads one optional attribute of the provider it is handed)

[OUTPUT]
- credential_owner_of: the principal a provider's credentials belong to, or ``None`` when they are shared

[POS]
MCP connection pool layer. A pooled session presents whatever its provider answers, to every chat that shares it. Two
providers that answer from different principals' stores (two agents' secrets) must therefore not share a session,
while providers of one principal built anew for every chat must. A provider that holds credentials of one principal
exposes a read-only ``credential_owner: str`` (an agent id); one that does not (an OAuth token kept per server name,
shared by every agent) has none. The attribute is optional so a provider written against ``MCPAuthProvider`` before
it existed keeps working unchanged: it is read as having no owner.
"""

from __future__ import annotations


def credential_owner_of(provider: object | None) -> str | None:
    """The principal *provider*'s credentials belong to: its non-empty ``credential_owner`` string, else ``None``.

    Anything but a non-empty string is no owner, so a provider that cannot name one is never keyed by an object
    identity (a mock, a number) that would split sessions that should be shared.
    """
    owner: object = getattr(provider, "credential_owner", None)
    return owner if isinstance(owner, str) and owner else None
