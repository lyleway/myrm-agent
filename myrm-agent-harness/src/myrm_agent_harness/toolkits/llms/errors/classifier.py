"""LLM error classifier for failover decisions.

Classifies exceptions from LLM providers (OpenAI, Anthropic, Google, Groq,
ZhipuAI, etc.) into ``ErrorKind`` categories and ``FailoverReason`` types.

Features multi-dimensional probe pipeline to handle nested gateway errors
(e.g., OpenRouter metadata.raw), disambiguate 400 Bad Request, and
identify specific local/remote edge cases.

[INPUT]
- errors.normalize::normalize_provider_error (POS: Normalized view of an LLM exception for the failure classifier)

[OUTPUT]
- ErrorKind: Classified LLM error category.
- classify_error: Classify an LLM exception into an ``ErrorKind`` using multi-probe pipeline.
- classify_failover_reason: Classify an LLM exception into a ``FailoverReason`` using deep inspection.
- is_quota_exhausted: Detect non-transient quota exhaustion or zero balance, which short transient retries cannot resolve.

[POS]
LLM error classifier for failover decisions.
"""

from __future__ import annotations

import re
from enum import Enum

import httpx

from ..transport.profile import UnsupportedProviderError
from .classifier_patterns import (
    _AUTH_RE,
    _BILLING_ERROR_CODES,
    _BILLING_RE,
    _CLOUDFLARE_CHALLENGE_RE,
    _CN_TRANSIENT_RATE_SIGNALS,
    _DUPLICATE_TOOL_USE_ID_RE,
    _HARD_PERIOD_QUOTA_RE,
    _HTTP_429_STATUS_RE,
    _IMAGE_TOO_LARGE_RE,
    _LONG_CONTEXT_TIER_RE,
    _MEDIA_REJECTED_RE,
    _MODEL_NOT_FOUND_RE,
    _OVERFLOW_CN_KEYWORDS,
    _OVERFLOW_COMPOUND_CHECKS,
    _OVERFLOW_EXACT_RE,
    _OVERLOADED_503_RE,
    _OVERLOADED_RE,
    _PAYLOAD_TOO_LARGE_RE,
    _PROVIDER_FORMAT_400_RE,
    _PROVIDER_POLICY_BLOCKED_RE,
    _RATE_LIMIT_RE,
    _REASONING_MANDATORY_RE,
    _SAFETY_BLOCK_RE,
    _SHORT_RATE_WINDOW_RE,
    _SOFT_USAGE_LIMIT_RE,
    _THINKING_SIGNATURE_RE,
    _TIMEOUT_RE,
    _TLS_TRANSPORT_RE,
    _USAGE_LIMIT_PATTERNS,
    _USAGE_LIMIT_TRANSIENT_SIGNALS,
)
from .error_payload import walk_exception_chain
from .error_types import FailoverReason
from .normalize import normalize_provider_error
from .provider_window import has_rejected_quota_window
from .retry_after import extract_retry_after as extract_retry_after
from .tls_rejection import rejects_certificate

# ============================================================================
# ErrorKind enum
# ============================================================================

_FAILOVERABLE_KINDS: frozenset[ErrorKind]


class ErrorKind(Enum):
    """Classified LLM error category."""

    CONTEXT_OVERFLOW = "context_overflow"
    RATE_LIMIT = "rate_limit"
    OVERLOADED = "overloaded"
    BILLING = "billing"
    TIMEOUT = "timeout"
    AUTH = "auth"
    SAFETY_BLOCK = "safety_block"
    FORMAT_ERROR = "format_error"
    RESPONSE_FORMAT_ERROR = "response_format_error"
    MODEL_NOT_FOUND = "model_not_found"
    CHALLENGE_BLOCKED = "challenge_blocked"
    TLS_CERTIFICATE = "tls_certificate"
    UNKNOWN = "unknown"

    @property
    def is_failoverable(self) -> bool:
        """Whether this error can potentially be resolved by switching models."""
        return self in _FAILOVERABLE_KINDS

    def to_failover_reason(self) -> FailoverReason:
        """Convert to FailoverReason (three-layer system)."""
        return _ERROR_KIND_TO_REASON.get(self, FailoverReason.UNKNOWN)


_FAILOVERABLE_KINDS = frozenset(
    {
        ErrorKind.CONTEXT_OVERFLOW,
        ErrorKind.RATE_LIMIT,
        ErrorKind.OVERLOADED,
        ErrorKind.BILLING,
        ErrorKind.TIMEOUT,
        ErrorKind.SAFETY_BLOCK,
        ErrorKind.RESPONSE_FORMAT_ERROR,
        ErrorKind.MODEL_NOT_FOUND,
        ErrorKind.CHALLENGE_BLOCKED,
        ErrorKind.TLS_CERTIFICATE,
    }
)

# Mapping: ErrorKind → FailoverReason
_ERROR_KIND_TO_REASON: dict[ErrorKind, FailoverReason] = {
    ErrorKind.CONTEXT_OVERFLOW: FailoverReason.CONTEXT_OVERFLOW,
    ErrorKind.RATE_LIMIT: FailoverReason.RATE_LIMIT,
    ErrorKind.OVERLOADED: FailoverReason.OVERLOADED,
    ErrorKind.BILLING: FailoverReason.BILLING,
    ErrorKind.TIMEOUT: FailoverReason.TIMEOUT,
    ErrorKind.AUTH: FailoverReason.AUTH_PERMANENT,
    ErrorKind.SAFETY_BLOCK: FailoverReason.SAFETY_BLOCK,
    ErrorKind.FORMAT_ERROR: FailoverReason.FORMAT_ERROR,
    ErrorKind.RESPONSE_FORMAT_ERROR: FailoverReason.RESPONSE_FORMAT_ERROR,
    ErrorKind.MODEL_NOT_FOUND: FailoverReason.MODEL_NOT_FOUND,
    ErrorKind.CHALLENGE_BLOCKED: FailoverReason.CHALLENGE_BLOCKED,
    ErrorKind.TLS_CERTIFICATE: FailoverReason.TLS_CERTIFICATE,
    ErrorKind.UNKNOWN: FailoverReason.UNKNOWN,
}

# Mapping: FailoverReason → ErrorKind
_REASON_TO_ERROR_KIND: dict[FailoverReason, ErrorKind] = {
    FailoverReason.CONTEXT_OVERFLOW: ErrorKind.CONTEXT_OVERFLOW,
    FailoverReason.LONG_CONTEXT_TIER: ErrorKind.CONTEXT_OVERFLOW,
    FailoverReason.RATE_LIMIT: ErrorKind.RATE_LIMIT,
    FailoverReason.OVERLOADED: ErrorKind.OVERLOADED,
    FailoverReason.BILLING: ErrorKind.BILLING,
    FailoverReason.TIMEOUT: ErrorKind.TIMEOUT,
    FailoverReason.AUTH_PERMANENT: ErrorKind.AUTH,
    FailoverReason.SESSION_EXPIRED: ErrorKind.AUTH,
    FailoverReason.SAFETY_BLOCK: ErrorKind.SAFETY_BLOCK,
    FailoverReason.THINKING_SIGNATURE: ErrorKind.FORMAT_ERROR,
    FailoverReason.REASONING_MANDATORY: ErrorKind.FORMAT_ERROR,
    FailoverReason.DUPLICATE_TOOL_USE_ID: ErrorKind.FORMAT_ERROR,
    FailoverReason.IMAGE_TOO_LARGE: ErrorKind.FORMAT_ERROR,
    FailoverReason.MEDIA_REJECTED: ErrorKind.FORMAT_ERROR,
    FailoverReason.FORMAT_ERROR: ErrorKind.FORMAT_ERROR,
    FailoverReason.RESPONSE_FORMAT_ERROR: ErrorKind.RESPONSE_FORMAT_ERROR,
    FailoverReason.CHALLENGE_BLOCKED: ErrorKind.CHALLENGE_BLOCKED,
    FailoverReason.TLS_CERTIFICATE: ErrorKind.TLS_CERTIFICATE,
    FailoverReason.PROVIDER_POLICY_BLOCKED: ErrorKind.MODEL_NOT_FOUND,
    FailoverReason.MODEL_NOT_FOUND: ErrorKind.MODEL_NOT_FOUND,
    FailoverReason.UNKNOWN: ErrorKind.UNKNOWN,
}

# ============================================================================
# Public API
# ============================================================================


def classify_error(exc: Exception) -> ErrorKind:
    """Classify an LLM exception into an ``ErrorKind`` using multi-probe pipeline."""
    return kind_of_reason(classify_failover_reason(exc))


def kind_of_reason(reason: FailoverReason) -> ErrorKind:
    """The ``ErrorKind`` a ``FailoverReason`` is reported as."""
    return _REASON_TO_ERROR_KIND.get(reason, ErrorKind.UNKNOWN)


def _is_transport_failure(exc: Exception) -> bool:
    """Whether *exc*, or a cause of it, is an httpx failure of the connection itself (no HTTP answer came back)."""
    return any(isinstance(cause, httpx.TransportError) for cause in walk_exception_chain(exc))


def is_http_429_status_text(text: str) -> bool:
    """Whether *text* carries an HTTP-status-framed 429 (not bare prose digits like 'line 429')."""
    return _HTTP_429_STATUS_RE.search(text) is not None


def _has_short_rate_signal(msg: str) -> bool:
    """Whether *msg* names a short rate window (RPM/TPM/per-minute/concurrency) or immediate Chinese retry."""
    return _SHORT_RATE_WINDOW_RE.search(msg) is not None or any(p in msg for p in _CN_TRANSIENT_RATE_SIGNALS)


def _has_transient_usage_signal(msg: str) -> bool:
    """Whether a generic usage-limit message carries an explicit retry or short rate-window hint."""
    return any(p in msg for p in _USAGE_LIMIT_TRANSIENT_SIGNALS) or _SHORT_RATE_WINDOW_RE.search(msg) is not None


def classify_failover_reason(exc: Exception) -> FailoverReason:
    """Classify an LLM exception into a ``FailoverReason`` using deep inspection.

    Priority (specific → broad):
      thinking_signature → duplicate_tool_use_id → image_too_large → media_rejected →
      long_context_tier → billing → rate_limit → provider_policy_blocked → auth →
      provider_format → safety_block → model_not_found → overloaded → context_overflow →
      tls_certificate → timeout → UNKNOWN
    """
    normalized = normalize_provider_error(exc)
    msg = normalized.message

    if not msg.strip() and not normalized.body:
        return FailoverReason.UNKNOWN

    # -1. A model id the transport cannot route is refused before any request is made: another key, a retry or a
    # later turn cannot change that, so it is the request that is wrong, like a rejected parameter.
    if any(isinstance(cause, UnsupportedProviderError) for cause in walk_exception_chain(exc)):
        return FailoverReason.FORMAT_ERROR

    # 0a. Anthropic thinking block signature invalid (400) — must precede generic 400
    if normalized.status_code == 400 and _THINKING_SIGNATURE_RE.search(msg):
        return FailoverReason.THINKING_SIGNATURE

    # 0a1. Mandatory reasoning constraint / reasoning_effort rejected (400) — must precede generic 400
    if normalized.status_code == 400 and _REASONING_MANDATORY_RE.search(msg):
        return FailoverReason.REASONING_MANDATORY

    # 0a2. Duplicate tool_use / tool_call_id — must precede generic 400
    if normalized.status_code == 400 and _DUPLICATE_TOOL_USE_ID_RE.search(msg):
        return FailoverReason.DUPLICATE_TOOL_USE_ID

    # 0b. Per-image size or Gateway payload limit exceeded — must precede generic 400 / overflow
    if _IMAGE_TOO_LARGE_RE.search(msg) or _PAYLOAD_TOO_LARGE_RE.search(msg):
        return FailoverReason.IMAGE_TOO_LARGE

    # 0b2. Model rejects multimodal input entirely — must precede generic 400
    if _MEDIA_REJECTED_RE.search(msg):
        return FailoverReason.MEDIA_REJECTED

    # 0c. Anthropic long-context tier gate (429) — must precede generic rate_limit
    if normalized.status_code == 429 and _LONG_CONTEXT_TIER_RE.search(msg):
        return FailoverReason.LONG_CONTEXT_TIER

    # 1. Billing & Quota Exhaustion (highest priority to avoid retry loops)
    if (
        (normalized.codes & _BILLING_ERROR_CODES)
        or _BILLING_RE.search(msg)
        or _QUOTA_EXHAUSTED_RE.search(msg)
        or has_rejected_quota_window(exc)
    ):
        return FailoverReason.BILLING

    # 1.5. Plan / Key / Period Quota Disambiguation (runs before explicit rate-limit & HTTP 429)
    if _HARD_PERIOD_QUOTA_RE.search(msg):
        if _has_short_rate_signal(msg):
            return FailoverReason.RATE_LIMIT
        return FailoverReason.BILLING

    if _SOFT_USAGE_LIMIT_RE.search(msg):
        if _has_transient_usage_signal(msg):
            return FailoverReason.RATE_LIMIT
        return FailoverReason.BILLING

    # 2. Explicit Rate Limit wording (no bare `\b429\b`)
    if _RATE_LIMIT_RE.search(msg):
        return FailoverReason.RATE_LIMIT

    # 2.5. Remaining generic usage-limit phrases (Rate Limit vs Billing)
    if any(p in msg for p in _USAGE_LIMIT_PATTERNS):
        if _has_transient_usage_signal(msg):
            return FailoverReason.RATE_LIMIT
        return FailoverReason.BILLING

    # 2.6. HTTP 429 status (structured status_code, or HTTP-framed 429 on status-less exceptions).
    # Evaluated after billing/quota disambiguation and never on non-429 HTTP statuses whose body
    # happens to mention digits "429" (e.g. HTTP 400 "Invalid JSON syntax at line 429").
    if normalized.status_code == 429 or (normalized.status_code is None and is_http_429_status_text(msg)):
        return FailoverReason.RATE_LIMIT

    # 3. Provider Policy / Guardrail Block (must precede generic 401/403 auth)
    if _PROVIDER_POLICY_BLOCKED_RE.search(msg):
        return FailoverReason.PROVIDER_POLICY_BLOCKED

    # 3.5. Cloudflare / WAF Anti-bot Challenge (must precede generic 401/403 auth fallback)
    is_html_doc = "<html" in msg or "<!doctype html" in msg
    if _CLOUDFLARE_CHALLENGE_RE.search(msg) or (is_html_doc and (normalized.status_code == 403 or "403" in msg)):
        return FailoverReason.CHALLENGE_BLOCKED

    # 4. Authentication (permanent credential / key errors)
    if _AUTH_RE.search(msg):
        return FailoverReason.AUTH_PERMANENT

    # 5. Model / Format / Safety (usually 400s or specific codes)
    if _PROVIDER_FORMAT_400_RE.search(msg):
        # API gateway validation error on LLM output (e.g., "must be in JSON format")
        # This is a model issue (weak model generated invalid JSON), not our bug
        return FailoverReason.RESPONSE_FORMAT_ERROR

    if _SAFETY_BLOCK_RE.search(msg):
        return FailoverReason.SAFETY_BLOCK

    # Model-not-found before overloaded: a 503 wrapper often matches service.?unavailable
    # while the inner message is a missing-model distributor error.
    if _MODEL_NOT_FOUND_RE.search(msg):
        return FailoverReason.MODEL_NOT_FOUND

    # 5. Overloaded (prioritize over generic timeout)
    if _OVERLOADED_RE.search(msg) or _OVERLOADED_503_RE.search(msg):
        return FailoverReason.OVERLOADED

    # 6. Context Overflow
    if _is_context_overflow(msg):
        return FailoverReason.CONTEXT_OVERFLOW

    # 6b. Rejected certificate: the request never reached a model and no retry changes the verdict. It must
    # precede the timeout rule, whose "connection error" pattern also matches the name of the exception a client
    # library wraps it in, and it is not a credential failure, so no key is rotated or cooled for it.
    if rejects_certificate(exc, msg):
        return FailoverReason.TLS_CERTIFICATE

    # 7. Transport/Timeouts (+ transient TLS: transport errors carrying an
    # SSL/TLS/handshake trace but no certificate verdict — same class
    # as connection reset, e.g. Bun's "unknown certificate verification
    # error" emitted on mid-handshake reset)
    # A client-library transport failure (read timeout, refused or reset connection, dropped stream) often has
    # no message of its own, so its type decides (unless an HTTP answer came back); the patterns below read the
    # wordings other layers add.
    if (
        (normalized.status_code is None and _is_transport_failure(exc))
        or _TIMEOUT_RE.search(msg)
        or _TLS_TRANSPORT_RE.search(msg)
    ):
        return FailoverReason.TIMEOUT

    # 8. Fallback Status Code Probes
    if normalized.status_code == 408:
        # The server gave up waiting for the request; sending it again can succeed.
        return FailoverReason.TIMEOUT

    if normalized.status_code == 400:
        # A generic 400 that isn't caught by above patterns is treated as a format error
        # to prevent infinite retry loops.
        return FailoverReason.FORMAT_ERROR

    if normalized.status_code == 403:
        if is_html_doc:
            return FailoverReason.CHALLENGE_BLOCKED
        return FailoverReason.AUTH_PERMANENT

    if normalized.status_code == 401:
        return FailoverReason.AUTH_PERMANENT

    if normalized.status_code == 402:
        return FailoverReason.BILLING

    if normalized.status_code == 413:
        if _PAYLOAD_TOO_LARGE_RE.search(msg) or _IMAGE_TOO_LARGE_RE.search(msg):
            return FailoverReason.IMAGE_TOO_LARGE
        return FailoverReason.CONTEXT_OVERFLOW

    # 424 is the upstream model failing on its own (Bedrock's ModelErrorException / ModelStreamErrorException):
    # another model or a later attempt can succeed, so it fails over like a 5xx instead of ending the run.
    if normalized.status_code in (424, 500, 502, 503, 504, 529):
        return FailoverReason.OVERLOADED

    return FailoverReason.UNKNOWN


def is_context_overflow(exc: Exception) -> bool:
    """Return ``True`` if *exc* signals a context-window overflow."""
    if classify_error(exc) == ErrorKind.CONTEXT_OVERFLOW:
        return True
    msg = normalize_provider_error(exc).message
    return _is_context_overflow(msg)


def is_payload_overflow(exc: Exception) -> bool:
    """Return ``True`` if *exc* indicates HTTP 413 or Payload/Request/Entity Too Large."""
    normalized = normalize_provider_error(exc)
    if normalized.status_code == 413:
        return True
    msg = normalized.message.lower()
    if _PAYLOAD_TOO_LARGE_RE.search(msg) or _IMAGE_TOO_LARGE_RE.search(msg):
        return True
    if "413" in msg and ("payload" in msg or "entity" in msg or "too large" in msg):
        return True
    reason = classify_failover_reason(exc)
    return reason == FailoverReason.IMAGE_TOO_LARGE


_QUOTA_EXHAUSTED_RE = re.compile(
    r"insufficient_quota"
    r"|(?<!token_)quota_exceeded"
    r"|exceeded your current quota"
    r"|exceeded your quota"
    r"|check your plan and billing details"
    r"|free tier limit exceeded"
    r"|daily limit exceeded"
    r"|per-day limit"
    r"|requests per day.*exhausted"
    r"|usage.?limit.?reached"
    r"|enforced.?spend.?limit.?reached"
    r"|额度用尽|额度耗尽|账户欠费|超出每日限额",
    re.IGNORECASE,
)


def is_quota_exhausted(exc: Exception) -> bool:
    """Return ``True`` if *exc* signals non-transient quota exhaustion or zero balance.

    Unlike momentary rate limits (e.g. RPM/TPM bursts that recover within seconds),
    quota exhaustion (daily quota, prepaid credit depleted, plan limits) cannot be
    resolved by short-interval transient retries.
    """
    normalized = normalize_provider_error(exc)
    msg = normalized.message
    if _QUOTA_EXHAUSTED_RE.search(msg):
        return True
    reason = classify_failover_reason(exc)
    return reason == FailoverReason.BILLING


# ============================================================================
# Internal helpers
# ============================================================================


def _is_context_overflow(msg: str) -> bool:
    """Check raw message string for context overflow patterns."""
    if _OVERFLOW_EXACT_RE.search(msg):
        return True

    for patterns in _OVERFLOW_COMPOUND_CHECKS:
        if all(p.search(msg) for p in patterns):
            return True

    return any(kw in msg for kw in _OVERFLOW_CN_KEYWORDS)
