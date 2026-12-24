"""Search failure classification and ErrorContext construction.

[INPUT]
- (none)

[OUTPUT]
- failure_kind: The one reading of a search failure: its SearchFailureKind, as the adapter declared it or as its status
  and words say, or None when it is none of the four; a context declared final is never re-read from its status or words
- is_quota_or_rate_limit_error: Whether a failure is the account's quota or the provider's throttle (chain hop +
  non-retryable)
- is_persistent_quota_depleted_error: Whether a failure is the account's own state (quota, credit, enablement) rather
  than a throttle; a 402 counts whether the exception carries it or a wrapping SearchAPIError holds it in its context
- is_retryable_search_error: Return True when a failed search attempt may succeed after backoff.
- is_gateway_fallback_failure: Whether a search that failed through the tool gateway may succeed with the user's own
  provider key
- ACCOUNT_STATE_SENTENCE: The one sentence the model reads for a search account that cannot serve requests
- failure_sentence: The concise sentence saying what failed, for the model; the account's own state is worded once, the
  rest is read from the failure's own words
- build_search_error_context: Build structured context for a single failed search attempt, with the kind stated once;
  a SearchAPIError an adapter raised keeps its context whole
- is_config_or_auth_context: Whether a context records a rejected credential or a configuration error; a declared-final
  context is never one, including a target-side 403
- failure_context: The context a SearchAPIError or an AllQueriesFailedError carries
- is_config_or_auth_failure: Whether a search failed for a reason only the owner of its configuration can fix (a missing
  key or endpoint, or a credential the provider turned away)
- batch_failure_context: The context standing for a batch of queries that all failed under one credential
- chain_failure_context: The context standing for a provider chain none of whose hops answered

[POS]
Search failure classification and ErrorContext construction. Every decision about a failed search (retry, chain hop,
cooldown, terminal stop) reads the one kind the failure has, so none of them words its own test. A failure no retry can
fix is recognised from the context of the error a search ends with, so every aggregation of failures hands that context
on.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import replace

from myrm_agent_harness.toolkits.web_search.core.exceptions import (
    AllQueriesFailedError,
    ErrorContext,
    SearchAPIError,
    SearchConfigError,
    SearchFailureKind,
)

# Words a failure's own text uses for a throttle or a spent quota. A provider's private numeric code is no word of
# this list: the adapter that knows the provider declares the kind of that code.
_QUOTA_RATE_LIMIT_MARKERS: frozenset[str] = frozenset({"429", "quota", "usage limit", "flowlimit", "rate limit"})
_CREDENTIAL_REJECTED_STATUSES: frozenset[int] = frozenset({401, 403})
_TRANSIENT_STATUSES: frozenset[int] = frozenset({408, 425, 500, 502, 503, 504})
# Statuses that answer the request itself (a malformed request, a missing endpoint): asking again changes nothing.
_FINAL_STATUSES: frozenset[int] = frozenset({400, 404, 405, 422})
_TRANSIENT_WORDS: tuple[str, ...] = (
    "502",
    "503",
    "504",
    "500",
    "timeout",
    "timed out",
    "connection refused",
    "broken pipe",
)


def _status_from_exception(exc: BaseException) -> int | None:
    code = getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code
    alt = getattr(exc, "http_status", None)
    if isinstance(alt, int):
        return alt
    return None


def failure_context(error: BaseException) -> ErrorContext | None:
    """The structured context a search failure carries: its own, or the one an aggregate kept for its failures."""
    if isinstance(error, SearchAPIError):
        return error.context
    if isinstance(error, AllQueriesFailedError):
        return error.primary_context
    return None


def _failure_status(exc: BaseException) -> int | None:
    """The HTTP status a failure carries: on the exception, or in the context of a ``SearchAPIError`` an adapter raised."""
    status = _status_from_exception(exc)
    if status is None and (context := failure_context(exc)) is not None:
        status = context.status_code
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


def _failure_text(exc: BaseException) -> str:
    """What a failure says, lowercased: its message and the body of the provider's answer."""
    context = failure_context(exc)
    body = (context.response_body if context is not None else None) or _response_body_snippet(exc) or ""
    return f"{exc!s} {body}".lower()


def failure_kind(exc: BaseException) -> SearchFailureKind | None:
    """The kind of a search failure, or None when it is none of the four: the one reading every decision shares.

    The kind an adapter declared in the failure's context stands. Otherwise the order below is the priority, and a
    status or a structure decides before a word does: a configuration error or a rejected credential (401, 403); the
    account's own verdict (402, or the phrase of an exceeded plan or usage limit); a throttle (429, or a quota or
    rate-limit word); a key the provider calls invalid, which no retry fixes; at last what a retry may outlast
    (a timeout or connection error, 408, 425, 5xx). A failure without a status is never read as the account's state
    from a quota word alone: that word is what a provider also writes for a per-second limit.
    """
    context = failure_context(exc)
    if context is not None and context.kind is not None:
        return context.kind
    if context is not None and context.declared_final:
        return None
    status = _failure_status(exc)
    if isinstance(exc, SearchConfigError) or status in _CREDENTIAL_REJECTED_STATUSES:
        return SearchFailureKind.CONFIG_OR_AUTH
    text = _failure_text(exc)
    if status == 402 or ("exceeds" in text and ("usage limit" in text or "plan" in text)):
        return SearchFailureKind.ACCOUNT_STATE
    if status == 429 or any(marker in text for marker in _QUOTA_RATE_LIMIT_MARKERS):
        return SearchFailureKind.RATE_LIMITED
    if "invalid api key" in text or "invalid_api_key" in text:
        return None
    # TimeoutError and ConnectionError are OSError subclasses.
    if isinstance(exc, OSError) or status in _TRANSIENT_STATUSES:
        return SearchFailureKind.TRANSIENT
    if status in _FINAL_STATUSES:
        return None
    # A connection error is told apart from the generic wrapper the clients name APIConnectionError.
    if any(word in text for word in _TRANSIENT_WORDS) or (
        "connectionerror" in text and "apiconnectionerror" not in text
    ):
        return SearchFailureKind.TRANSIENT
    return None


def is_quota_or_rate_limit_error(exc: BaseException) -> bool:
    """Whether a failure is the account's own state or the provider's throttle: the chain moves on, and a retry waits."""
    return failure_kind(exc) in (SearchFailureKind.ACCOUNT_STATE, SearchFailureKind.RATE_LIMITED)


def is_persistent_quota_depleted_error(exc: BaseException) -> bool:
    """Whether a failure is the account's own state (spent quota or credit, a service not enabled) rather than a throttle.

    A 402 is the account's own verdict whatever the body says. The chain sees the failure after ``WebSearcher`` wrapped
    it in a ``SearchAPIError``, which keeps the status and the kind in its context instead of on the exception.
    """
    return failure_kind(exc) is SearchFailureKind.ACCOUNT_STATE


def is_retryable_search_error(exc: BaseException) -> bool:
    """Return True when a failed search attempt may succeed after backoff."""
    return failure_kind(exc) is SearchFailureKind.TRANSIENT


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


# The account's own state says nothing the model could act on and nothing that varies with the provider, so it is worded
# once. The words avoid what the loop guard reads as a sandbox boundary (permission or access denied, forbidden), and the
# first clause carries the decision so the per-query reason, which is cut at 100 characters, still holds it.
ACCOUNT_STATE_SENTENCE = (
    "Search service account cannot serve requests; retrying or rewording will not help. "
    "Its owner must resolve it: quota or balance used up, service not enabled, or key and plan mismatch."
)


def failure_sentence(error: BaseException) -> str:
    """A concise sentence saying what failed, for the model, without the stack-trace noise.

    The account's own state is worded by ``ACCOUNT_STATE_SENTENCE`` whatever the provider wrote. Otherwise the words
    decide before the exception class does: a provider failure reaches this point wrapped in generic connection or
    timeout classes. The sentence is applied to the raw failure and again to the ``SearchAPIError`` that wraps it.
    """
    if failure_kind(error) is SearchFailureKind.ACCOUNT_STATE:
        return ACCOUNT_STATE_SENTENCE

    error_str = str(error)
    error_lower = error_str.lower()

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


def build_search_error_context(
    exc: BaseException,
    *,
    query: str,
    provider: str,
    attempt_index: int,
    error_code: str | None = None,
    kind: SearchFailureKind | None = None,
) -> ErrorContext:
    """Build structured context for a single failed search attempt, with the kind stated once.

    ``error_code`` and ``kind`` are what an adapter knows of its provider's answer and the failure does not show; the
    kind is otherwise read from the failure by ``failure_kind``. A provider adapter may raise a ``SearchAPIError`` of
    its own: the context it attached has already said all it knows (status, code, body, kind), so it stands whole and
    only gains this attempt's query and metadata.
    """
    own = exc.context if isinstance(exc, SearchAPIError) else ErrorContext()
    resolved = kind or failure_kind(exc)
    return replace(
        own,
        query=query,
        status_code=_failure_status(exc),
        error_code=error_code or own.error_code,
        response_body=own.response_body or _response_body_snippet(exc),
        retryable=resolved is SearchFailureKind.TRANSIENT,
        kind=resolved,
        metadata={**own.metadata, "provider": provider, "attempt_index": str(attempt_index)},
    )


def is_config_or_auth_context(context: ErrorContext | None) -> bool:
    """Whether a failure's context records one no retry can fix: a rejected credential or a configuration error.

    ``build_search_error_context`` states the kind of every failure it wraps, so a missing key (it never reaches a
    server, so it has no status) and a key the provider turned away with some other status than 401 or 403 (Brave
    answers 422, Google 400, the Volcengine search API an error envelope under HTTP 200: their adapters raise a
    ``SearchConfigError``) are recognised by their kind, and this predicate reads no provider's wire format. A context
    that states no kind is read by its status alone.
    """
    if context is None:
        return False
    if context.kind is not None:
        return context.kind is SearchFailureKind.CONFIG_OR_AUTH
    if context.declared_final:
        return False
    return context.status_code in _CREDENTIAL_REJECTED_STATUSES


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
