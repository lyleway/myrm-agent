"""How a failed call to a paid media provider may be repeated.

A paid generation request is not idempotent: sending it again after the provider already took it creates a second
paid job. Every media engine therefore has to ask the same questions before it repeats a call, and answers them here so
they have one definition. An engine whose call went through the tool gateway also asks whether the failure is the
gateway's own, which the user's own provider key gets past.

[INPUT]
- httpx (POS: the exception types the media engines' HTTP calls raise)

[OUTPUT]
- SubmitOutcome: what a failed submission says about the provider having accepted the request
- UpstreamRefusedError: the provider answered a submission with an explicit refusal inside a successful HTTP response
- classify_submit_failure(): the SubmitOutcome of a failed submission
- is_transient_read_failure(): whether a failed read of an accepted job (its status or its result) may succeed when
  repeated
- is_gateway_failure(): whether a failed call through the tool gateway is the gateway's own failure (down, out of
  balance or too slow), so the same request may go to the provider over the user's own key

[POS]
Pure classification with no state and no I/O. Engines send a submission again only after NOT_ACCEPTED, and read an
accepted job again only after a transient read failure; every other failure ends the attempt. The one deliberate
repeat after an uncertain failure is the gateway bypass: the user configured their own key as the fallback, and the
gateway's failure says nothing about the request itself.
"""

from __future__ import annotations

from enum import StrEnum

import httpx


class SubmitOutcome(StrEnum):
    """What a failed submission tells about the provider having accepted the request."""

    NOT_ACCEPTED = "not_accepted"
    """The request never reached the provider's work queue, so sending it again cannot create a second paid job."""

    REJECTED = "rejected"
    """The provider refused the request outright; sending it again cannot help."""

    UNCERTAIN = "uncertain"
    """The provider may have accepted the request; sending it again could create a second paid job."""


class UpstreamRefusedError(RuntimeError):
    """The provider refused a submission with an error status carried in the body of a successful HTTP response."""


# A rate limit refuses the request before any work is queued; the other 4xx statuses refuse it for good.
_RATE_LIMITED = 429
_SERVER_ERROR_FLOOR = 500

# Statuses a later read may not repeat: request timeout, too early, rate limited.
_TRANSIENT_READ_STATUSES = frozenset({408, 425, 429})

# Statuses with which the tool gateway reports its own failure: out of balance, or the gateway or its upstream down or
# too slow.
_GATEWAY_FAILURE_STATUSES = frozenset({402, 502, 503, 504})


def classify_submit_failure(exc: BaseException) -> SubmitOutcome:
    """Classify a failed submission; only an exception that proves the provider never took the request is NOT_ACCEPTED.

    A read timeout, a dropped connection or a 5xx may all happen after the provider queued the job, and a gateway can
    answer 5xx for work its upstream accepted, so they stay UNCERTAIN; so does any exception this module does not know.
    """
    if isinstance(exc, httpx.ConnectError | httpx.ConnectTimeout | httpx.PoolTimeout):
        return SubmitOutcome.NOT_ACCEPTED
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status == _RATE_LIMITED:
            return SubmitOutcome.NOT_ACCEPTED
        if status < _SERVER_ERROR_FLOOR:
            return SubmitOutcome.REJECTED
        return SubmitOutcome.UNCERTAIN
    if isinstance(exc, UpstreamRefusedError):
        return SubmitOutcome.REJECTED
    return SubmitOutcome.UNCERTAIN


def is_transient_read_failure(exc: BaseException) -> bool:
    """True for a failed read that may succeed when repeated: a timeout, a transport failure, 408/425/429 or 5xx.

    A read the provider refuses (any other 4xx) fails the same way next time, and anything this module does not know
    (a malformed body, a policy block) is not a transport problem, so neither is repeated.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status in _TRANSIENT_READ_STATUSES or status >= _SERVER_ERROR_FLOOR
    return isinstance(exc, httpx.TransportError)


def is_gateway_failure(exc: BaseException) -> bool:
    """True when a call that went through the tool gateway failed because of the gateway: down, out of balance or slow.

    A timeout is recognised by its type, because a real httpx timeout carries no text. A status of 402, 502, 503 or 504
    is read from the response of an HTTPStatusError, or from the `status_code` that provider errors carry. Any other
    failure is the gateway's only when its words name a missing credit or a timeout; a bad request, a refused key or a
    rate limit is not.
    """
    if isinstance(exc, httpx.TimeoutException):
        return True
    status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else getattr(exc, "status_code", None)
    if status in _GATEWAY_FAILURE_STATUSES:
        return True
    message = str(exc).lower()
    return "insufficient" in message or "timeout" in message
