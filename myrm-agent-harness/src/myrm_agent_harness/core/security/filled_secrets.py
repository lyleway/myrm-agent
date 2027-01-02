"""Secret values the browser filled into pages from the credential vault, kept per browser context.

[INPUT]
- weakref::WeakKeyDictionary (POS: keys a context by identity, so its entry ends with the context)

[OUTPUT]
- FilledSecrets: the values filled into each browser context, which the page snapshot masks wherever they show
- get_filled_secrets: the process-wide FilledSecrets

[POS]
Foundational security primitive in core/security/. A fill can write a secret into a field that is not a password field
(a text input, or a revealed copy of a password), and the page may show the same text again as static text. The
snapshot therefore masks every element that holds a filled value, not only password fields. Values are scoped to the
browser context they were filled in, so they never mask the pages of another context.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

if TYPE_CHECKING:
    from patchright.async_api import BrowserContext


class FilledSecrets:
    """The secret values filled into each browser context."""

    def __init__(self) -> None:
        self._by_context: WeakKeyDictionary[BrowserContext, set[str]] = WeakKeyDictionary()

    def remember(self, context: BrowserContext, secret: str) -> None:
        """Record that *secret* was written into a page of *context*."""
        self._by_context.setdefault(context, set()).add(secret)

    def values_in(self, context: BrowserContext) -> frozenset[str]:
        """The secret values written into pages of *context*."""
        return frozenset(self._by_context.get(context, ()))


_filled_secrets = FilledSecrets()


def get_filled_secrets() -> FilledSecrets:
    """Get the process-wide FilledSecrets instance."""
    return _filled_secrets
