"""An in-memory MCP OAuth token store that plays back scripted refresh outcomes.

[INPUT]
- toolkits.mcp.oauth (POS: the token store protocol it implements and the failure type it returns)

[OUTPUT]
- MemoryTokenStore: holds one token, answers each refresh exchange with the next scripted outcome (a new token, a
  typed failure, or an exception to raise) and then with its standing ``repeat`` outcome, and counts the reads,
  exchanges and deletions it was asked for, and gives an unbound token the origin that first uses it
- Outcome: what one scripted exchange can be

[POS]
Harness pytest-only helper so tests of the OAuth provider's treatment of a failing token endpoint, alone and behind a
real pool, run against a store that holds real state instead of a mock that remembers nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from myrm_agent_harness.toolkits.mcp.oauth import MCPOAuthConfig, MCPOAuthRefreshFailure, MCPOAuthToken

Outcome = MCPOAuthToken | MCPOAuthRefreshFailure | Exception


class MemoryTokenStore:
    """Holds one token, plays back scripted exchange outcomes, and counts what the provider asks of it.

    ``repeat`` is how the issuer answers once the script is spent: a test changes it to take the issuer down or bring
    it back.
    """

    def __init__(
        self,
        token: MCPOAuthToken | None,
        outcomes: Sequence[Outcome] = (),
        *,
        repeat: Outcome | None = None,
        during_exchange: Callable[[MemoryTokenStore], None] | None = None,
    ) -> None:
        self.token = token
        self.repeat = repeat
        self.reads = 0
        self.exchanges = 0
        self.deletions = 0
        self._outcomes = list(outcomes)
        self._during_exchange = during_exchange

    async def get_token(self, server_name: str) -> MCPOAuthToken | None:
        self.reads += 1
        return self.token

    async def save_token(self, server_name: str, token: MCPOAuthToken) -> None:
        self.token = token

    async def delete_token(self, server_name: str) -> None:
        self.token = None
        self.deletions += 1

    async def bind_server_origin(self, server_name: str, server_origin: str) -> None:
        """Give an unbound token its origin and change nothing else, as the real store does."""
        if self.token is not None and self.token.server_origin is None:
            self.token = self.token.model_copy(update={"server_origin": server_origin})

    async def refresh_token_exchange(
        self, server_name: str, oauth_config: MCPOAuthConfig, refresh_token: str
    ) -> MCPOAuthToken | MCPOAuthRefreshFailure:
        """Answer with the next scripted outcome; a new token is stored first, as the real store does."""
        self.exchanges += 1
        if self._during_exchange is not None:
            self._during_exchange(self)
        if self._outcomes:
            outcome = self._outcomes.pop(0)
        elif self.repeat is not None:
            outcome = self.repeat
        else:
            raise IndexError("the exchange was not scripted")
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, MCPOAuthToken):
            self.token = outcome
        return outcome
