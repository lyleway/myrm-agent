"""Web Search exceptions with structured error info and format_for_llm protocol.

[INPUT]
- (none)

[OUTPUT]
- WebSearchError: base exception (implements format_for_llm protocol)
- SearchFailureKind: what a failed search asks of whoever acts on it (fix the configuration, wait for the account, wait
  a moment, or try again)
- ErrorContext: structured error context dataclass (query, status_code, error_code, response_body, retryable, metadata, kind, declared_final)
- SearchAPIError: API failure with ErrorContext (kind, declared_final, retryable, status_code)
- SearchConfigError: configuration error (a missing key or endpoint, or a key the provider turned away)
- AllQueriesFailedError: all queries failed with failure details

[POS]
Web Search exception hierarchy. All exceptions implement format_for_llm() so
tool_interceptor_middleware can pass structured diagnostics to the LLM.
"""

import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Self


class SearchFailureKind(StrEnum):
    """What a failed search asks of whoever acts on it; the failures that fit none of these stay unclassified."""

    # A missing or rejected credential, or an endpoint that is not configured: only the owner of the configuration can fix it.
    CONFIG_OR_AUTH = "config_or_auth"
    # The account behind the key has no quota or credit left, is not enabled for the service, or is on a plan the request
    # does not fit: every request meets the same answer until its owner acts.
    ACCOUNT_STATE = "account_state"
    # The provider throttles the request: a short wait helps.
    RATE_LIMITED = "rate_limited"
    # The provider or the network failed for now: the same request may succeed when asked again.
    TRANSIENT = "transient"


@dataclass
class ErrorContext:
    """Structured error context for search failures.

    ``kind`` is what the failure asks for, stated once where it is raised (an adapter that knows its provider's codes
    declares it, otherwise it is inferred from the failure) so that every reader of the failure agrees. ``declared_final``
    states that an adapter declared the failure as none of the four kinds, so the status and words are not read as one.
    """

    query: str | None = None
    status_code: int | None = None
    error_code: str | None = None
    response_body: str | None = None
    timestamp: float = field(default_factory=time.time)
    retryable: bool = False
    metadata: dict[str, str] = field(default_factory=dict)
    kind: SearchFailureKind | None = None
    declared_final: bool = False


# What the model is told when the search account itself cannot serve: no retry and no other query changes the answer.
_ACCOUNT_STATE_HINT = (
    "Hint: Do not retry or reword the query. Tell the user the search account needs attention, "
    "or continue without web search."
)


class WebSearchError(Exception):
    """Web Search base exception with format_for_llm protocol."""

    def __init__(self, message: str):
        self.message = message
        super().__init__(message)

    def format_for_llm(self) -> str:
        return f"Error: {self.message}"


class SearchAPIError(WebSearchError):
    """Search API unavailable or returned error (with ErrorContext diagnostics)."""

    def __init__(self, message: str, context: ErrorContext | None = None):
        super().__init__(message)
        self.context = context or ErrorContext()

    def __str__(self) -> str:
        # The user's query stays out of this text: error classifiers match quota / rate-limit markers against it, and
        # a query such as "how to raise an API quota" must never read as a provider failure signal.
        parts = [self.message]
        if self.context.status_code:
            parts.append(f"status={self.context.status_code}")
        if self.context.error_code:
            parts.append(f"code={self.context.error_code}")
        return " | ".join(parts)

    def format_for_llm(self) -> str:
        ctx = self.context
        parts = [f"Error: {self.message}"]

        if ctx.error_code:
            parts.append(f"Error Code: {ctx.error_code}")
        if ctx.status_code:
            parts.append(f"HTTP Status: {ctx.status_code}")
        if ctx.kind is SearchFailureKind.ACCOUNT_STATE:
            parts.append(f"\n{_ACCOUNT_STATE_HINT}")
        elif ctx.retryable:
            parts.append("\nHint: This error is retryable. Wait a moment and try again.")
        else:
            parts.append(
                "\nHint: This error is not retryable. Check the search configuration or try a different query."
            )
        if ctx.query:
            parts.append(f"\nDiagnostic Info:\n  - query: {ctx.query}")

        return "\n".join(parts)


class SearchConfigError(WebSearchError):
    """Search configuration error: a missing credential or endpoint, or a key the provider turned away."""

    def __init__(self, message: str, config_key: str | None = None):
        super().__init__(message)
        self.config_key = config_key

    @classmethod
    def key_rejected(cls, provider: str) -> Self:
        """The provider answered that it does not accept the key.

        The wording carries the phrase the message classifier reads as a rejected key, so every adapter that recognises
        such an answer raises this error instead of composing its own text.
        """
        return cls(f"{provider} search reported an invalid API key", config_key="api_key")

    def __str__(self) -> str:
        if self.config_key:
            return f"{self.message} (config_key={self.config_key})"
        return self.message

    def format_for_llm(self) -> str:
        parts = [f"Error: {self.message}"]
        if self.config_key:
            parts.append(f"\nDiagnostic Info:\n  - config_key: {self.config_key}")
        parts.append(
            "\nHint: This is a server configuration issue. The search service cannot be used until it is resolved."
        )
        return "\n".join(parts)


class AllQueriesFailedError(WebSearchError):
    """All queries failed (with failure details)."""

    def __init__(
        self,
        message: str,
        failed_queries: list[tuple[str, str]] | None = None,
        primary_context: ErrorContext | None = None,
    ):
        super().__init__(message)
        self.failed_queries = failed_queries or []
        self.primary_context = primary_context
        self.timestamp = time.time()

    def __str__(self) -> str:
        if self.failed_queries:
            failed_info = ", ".join([f"{q[:20]}..." for q, _ in self.failed_queries[:3]])
            return f"{self.message} | failed: {failed_info} (total: {len(self.failed_queries)})"
        return self.message

    def format_for_llm(self) -> str:
        parts = [f"Error: {self.message}"]

        ctx = self.primary_context
        if ctx:
            if ctx.error_code:
                parts.append(f"Error Code: {ctx.error_code}")
            if ctx.kind is SearchFailureKind.ACCOUNT_STATE:
                parts.append(f"\n{_ACCOUNT_STATE_HINT}")
            elif ctx.retryable:
                parts.append(
                    "\nHint: This error is retryable. Wait a moment and try again with the same or simplified queries."
                )
            else:
                parts.append(
                    "\nHint: This error is not retryable. Try different search queries or check if the search service is available."
                )
        else:
            parts.append("\nHint: Try different or simpler search queries.")

        if self.failed_queries:
            parts.append(f"\nFailed queries ({len(self.failed_queries)}):")
            for query, reason in self.failed_queries[:5]:
                parts.append(f'  - "{query[:50]}": {reason[:100]}')

        return "\n".join(parts)
