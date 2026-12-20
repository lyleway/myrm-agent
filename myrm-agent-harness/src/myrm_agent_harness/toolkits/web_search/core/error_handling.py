"""Search failure classification and ErrorContext construction.

[INPUT]
- (none)

[OUTPUT]
- is_quota_or_rate_limit_error: Quota / rate-limit detection (chain hop + non-retryable)
- is_persistent_quota_depleted_error: Detect persistent account quota exhaustion vs transient rate limits; a 402 counts
  whether the exception carries it or a wrapping SearchAPIError holds it in its context
- is_retryable_search_error: Return True when a failed search attempt may succeed after backoff.
- is_gateway_fallback_failure: Whether a search that failed through the tool gateway may succeed with the user's own
  provider key
- failure_sentence: The concise sentence saying what failed, for the model and the logs; read from the failure's own words
- build_search_error_context: Build structured context for a single failed search attempt; a wrapped SearchAPIError
  keeps the status its own context recorded
- is_config_or_auth_context: Whether a context records a rejected credential (401, 403) or a configuration error (a
  missing key, or a key an adapter recognised as turned away)
- failure_context: The context a SearchAPIError or an AllQueriesFailedError carries
- is_config_or_auth_failure: Whether a search failed for a reason only the owner of its configuration can fix (a missing
  key or endpoint, or a credential the provider turned away)
- batch_failure_context: The context standing for a batch of queries that all failed under one credential
- chain_failure_context: The context standing for a provider chain none of whose hops answered

[POS]
Search failure classification and ErrorContext construction. A failure no retry can fix is recognised from the context
of the error a search ends with, so every aggregation of failures hands that context on.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence

from myrm_agent_harness.toolkits.web_search.core.exceptions import (
    AllQueriesFailedError,
    ErrorContext,
    SearchAPIError,
    SearchConfigError,
)

_QUOTA_RATE_LIMIT_MARKERS: frozenset[str] = frozenset(
    {
        "429",
        "10406",
        "10407",
        "700429",
        "quota",
        "usage limit",
        "flowlimit",
        "rate limit",
    }
)


def _status_from_exception(exc: BaseException) -> int | None:
    code = getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code
    alt = getattr(exc, "http_status", None)
    if isinstance(alt, int):
        return alt
    return None


def _failure_status(exc: BaseException) -> int | None:
    """The HTTP status a failure carries: on the exception, or in the context of a ``SearchAPIError`` an adapter raised."""
    status = _status_from_exception(exc)
    if status is None and isinstance(exc, SearchAPIError):
        status = exc.context.status_code
    return status


def _response_body_snippet(exc: BaseException, max_len: int = 2000) -> str | None:
    for attr in ("response", "body"):
        raw = getattr(exc, attr, None)
        if raw is None:
            continue
        text = raw if isinstance(raw, str) else str(raw)
        if text.strip():
            return text[:max_len]
    msg = str(exc).strip()
    return msg[:max_len] if msg else None


def _text_indicates_quota_or_rate_limit(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _QUOTA_RATE_LIMIT_MARKERS)


def is_quota_or_rate_limit_error(exc: BaseException) -> bool:
    """Quota / rate-limit failures should hop chain providers and skip intra-hop retry."""
    if _text_indicates_quota_or_rate_limit(str(exc)):
        return True
    if isinstance(exc, SearchAPIError) and exc.context is not None:
        body = exc.context.response_body or ""
        if _text_indicates_quota_or_rate_limit(body):
            return True
        if exc.context.status_code == 429:
            return True
    status = _status_from_exception(exc)
    return status == 429


def is_retryable_search_error(exc: BaseException) -> bool:
    """Return True when a failed search attempt may succeed after backoff."""
    text = str(exc).lower()

    # Non-retryable: quota/plan limit or invalid credentials — must check before
    # status codes because a gateway may wrap a provider's quota error in a generic 5xx.
    if is_quota_or_rate_limit_error(exc):
        return False
    if "exceeds" in text and ("usage limit" in text or "plan" in text):
        return False
    if "invalid api key" in text or "invalid_api_key" in text:
        return False

    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, ConnectionError, OSError)):
        return True
    status = _status_from_exception(exc)
    if status is not None:
        if status in (408, 425, 500, 502, 503, 504):
            return True
        if status in (400, 401, 403, 404, 405, 422):
            return False

    if "502" in text or "503" in text or "504" in text or "500" in text:
        return True
    if "timeout" in text or "timed out" in text:
        return True
    # Match real connection errors but not a generic APIConnectionError wrapper
    if "connection refused" in text or "broken pipe" in text:
        return True
    return bool("connectionerror" in text and "apiconnectionerror" not in text)


_GATEWAY_FALLBACK_MARKERS: tuple[str, ...] = ("502", "503", "504", "402", "insufficient", "timeout")


def is_gateway_fallback_failure(exc: BaseException) -> bool:
    """Whether a search that failed through the tool gateway may succeed with the user's own provider key.

    A timeout, or an answer whose own text names a gateway outage, a timeout or a credit the gateway ran out of. A
    rejected credential (401, 403) or a throttled request (429) stays as it is: the user's key would meet the same answer.
    """
    if isinstance(exc, TimeoutError):
        return True
    if _failure_status(exc) in (401, 403, 429):
        return False
    text = str(exc).lower()
    return any(marker in text for marker in _GATEWAY_FALLBACK_MARKERS)


def failure_sentence(error: BaseException) -> str:
    """A concise sentence saying what failed, for the model and the logs, without the stack-trace noise.

    The words decide before the exception class does: a provider failure reaches this point wrapped in generic connection
    or timeout classes. The sentence is applied to the raw failure and again to the ``SearchAPIError`` that wraps it.
    """
    error_str = str(error)
    error_lower = error_str.lower()

    if "exceeds" in error_lower and ("usage limit" in error_lower or "plan" in error_lower):
        return "Search service quota exceeded — upgrade your plan or use a different API key"
    if "invalid api key" in error_lower or "invalid_api_key" in error_lower:
        return "Search service authentication failed — invalid API key"
    if "rate limit" in error_lower or "429" in error_str:
        return "Search service rate limit exceeded (429 Too Many Requests)"
    if "401" in error_str or "unauthorized" in error_lower:
        return "Search service authentication failed (401 Unauthorized)"
    if "403" in error_str or "forbidden" in error_lower:
        return "Search service access denied (403 Forbidden)"
    if "502" in error_str:
        return "Search service unavailable (502 Bad Gateway)"
    if "503" in error_str:
        return "Search service temporarily unavailable (503 Service Unavailable)"
    if "504" in error_str:
        return "Search service timeout (504 Gateway Timeout)"

    # Generic connection / timeout errors (checked after the semantic matches)
    if "connection refused" in error_lower:
        return "Cannot connect to search service"
    if "connectionerror" in error_lower and "apiconnectionerror" not in error_lower:
        return "Cannot connect to search service"
    if "timeouterror" in error_lower or "timed out" in error_lower:
        return "Search request timeout"

    if "jsondecode" in error_lower or "expecting value" in error_lower:
        return "Search service returned invalid response"

    short_msg = error_str[:100] if len(error_str) > 100 else error_str
    return f"{type(error).__name__}: {short_msg}"


_PERSISTENT_QUOTA_MARKERS: frozenset[str] = frozenset(
    {
        "quota",
        "quota_exceeded",
        "insufficient_quota",
        "usage limit",
        "plan limit",
        "monthly limit",
        "monthly_limit_reached",
        "credit limit",
        "out of credits",
        "payment required",
    }
)


def is_persistent_quota_depleted_error(exc: BaseException) -> bool:
    """Return True when an error denotes account quota/credit exhaustion rather than transient rate limits.

    A 402 is the account's own verdict whatever the body says. The chain sees the failure after ``WebSearcher`` wrapped it
    in a ``SearchAPIError``, which keeps the status in its context instead of on the exception.
    """
    status = exc.context.status_code if isinstance(exc, SearchAPIError) else _status_from_exception(exc)
    if status == 402:
        return True
    body = _response_body_snippet(exc) or ""
    combined = f"{exc!s} {body}".lower()
    return any(marker in combined for marker in _PERSISTENT_QUOTA_MARKERS)


def build_search_error_context(
    exc: BaseException,
    *,
    query: str,
    provider: str,
    attempt_index: int,
    error_code: str | None = None,
) -> ErrorContext:
    """Build structured context for a single failed search attempt.

    A provider adapter may raise a ``SearchAPIError`` of its own, which keeps the HTTP status in its context rather
    than on the exception, so the wrapping context takes the status from there.
    """
    body = _response_body_snippet(exc)
    retryable = is_retryable_search_error(exc)
    metadata: dict[str, str] = {
        "provider": provider,
        "attempt_index": str(attempt_index),
    }
    return ErrorContext(
        query=query,
        status_code=_failure_status(exc),
        error_code=error_code or type(exc).__name__,
        response_body=body,
        retryable=retryable,
        metadata=metadata,
    )


_CREDENTIAL_REJECTED_STATUSES: frozenset[int] = frozenset({401, 403})


def is_config_or_auth_context(context: ErrorContext | None) -> bool:
    """Whether a failure's context records one no retry can fix: a rejected credential or a configuration error.

    A missing key never reaches a server, so it has no status; ``build_search_error_context`` records the class of the
    exception it wrapped as the error code, and that names it here. A provider that turns a key away with something
    other than a 401 or 403 (Brave answers 422, Google 400, the Volcengine search API an error envelope under HTTP 200)
    has its adapter raise the same ``SearchConfigError``, so this predicate reads no provider's wire format.
    """
    if context is None:
        return False
    return context.status_code in _CREDENTIAL_REJECTED_STATUSES or context.error_code == SearchConfigError.__name__


def failure_context(error: BaseException) -> ErrorContext | None:
    """The structured context a search failure carries: its own, or the one an aggregate kept for its failures."""
    if isinstance(error, SearchAPIError):
        return error.context
    if isinstance(error, AllQueriesFailedError):
        return error.primary_context
    return None


def is_config_or_auth_failure(error: BaseException) -> bool:
    """Whether a search failed for a reason only the owner of its configuration can fix.

    A missing key or endpoint is raised as a ``SearchConfigError`` as it is; a key the provider turned away reaches the
    caller as the ``SearchAPIError`` of a provider, or the ``AllQueriesFailedError`` a chain or a batch of queries ends
    with, and its context records it. No retry, another query or another model changes the outcome.
    """
    return isinstance(error, SearchConfigError) or is_config_or_auth_context(failure_context(error))


def batch_failure_context(errors: Iterable[BaseException]) -> ErrorContext | None:
    """The context standing for a batch of queries that all failed under one credential.

    A rejected credential or a configuration error fails every query of the batch alike, so it decides the batch even
    when another query failed first for an unrelated reason. Without one, the first failure's context stands.
    """
    contexts = [context for error in errors if (context := failure_context(error)) is not None]
    for context in contexts:
        if is_config_or_auth_context(context):
            return context
    return contexts[0] if contexts else None


def chain_failure_context(errors: Sequence[BaseException], hop_count: int) -> ErrorContext | None:
    """The context standing for a provider chain none of whose hops answered.

    The chain is settled only when every one of its ``hop_count`` hops was tried and each was turned away by its
    credential or its configuration: neither a retry nor a later search fixes that, so the last hop's context stands.
    A hop that failed for another reason, was benched, or was never reached may still answer, so the context then comes
    from the latest failure no credential explains, and from nothing when there is none.
    """
    contexts = [failure_context(error) for error in errors]
    if len(contexts) == hop_count and all(is_config_or_auth_context(context) for context in contexts):
        return contexts[-1]
    return next(
        (context for context in reversed(contexts) if context is not None and not is_config_or_auth_context(context)),
        None,
    )
