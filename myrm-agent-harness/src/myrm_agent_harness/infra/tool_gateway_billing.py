"""Whether a failed call through the tool gateway was billed, which decides if the user's own provider key may repeat it.

The gateway reserves the work units of a call, forwards it, and commits them only on a 2xx answer; any other answer,
or a failure to reach the provider, releases them. A client-side timeout proves nothing, since the gateway may still
commit after the client has given up. So a failed call is repeated over the user's own key only with proof that the
gateway billed nothing: the request never left the client, or the gateway answered with one of its failure statuses.

[INPUT]
- httpx (POS: the transport errors that prove the request never left the client)

[OUTPUT]
- NOT_SENT_ERRORS: transport errors raised before any byte of the request reached its server
- GATEWAY_FAILURE_STATUSES: statuses the gateway answers with when it is out of balance, or it or its upstream is down
- is_unbilled_gateway_failure(): whether a failed call through the gateway is proven unbilled

[POS]
Pure classification with no state and no I/O, shared by every engine that routes through the gateway. An engine passes a
status only when an HTTP response of the gateway carried it: a status a provider writes into a body belongs to an answer
the gateway has already committed.
"""

from __future__ import annotations

from typing import Final

import httpx

NOT_SENT_ERRORS: Final = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)

# Conservative set: the gateway's own failures, for which the user's key can succeed where the gateway did not.
GATEWAY_FAILURE_STATUSES: Final = frozenset({402, 502, 503, 504})


def is_unbilled_gateway_failure(exc: BaseException, http_status: int | None) -> bool:
    """Whether a failed call through the gateway is proven unbilled: it never left the client, or the gateway said so.

    An engine that wraps a transport error keeps the original as the cause, so the cause is checked as well.
    """
    if isinstance(exc, NOT_SENT_ERRORS) or isinstance(exc.__cause__, NOT_SENT_ERRORS):
        return True
    return http_status in GATEWAY_FAILURE_STATUSES
