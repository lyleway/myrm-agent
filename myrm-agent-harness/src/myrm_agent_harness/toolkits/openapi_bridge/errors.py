"""Failures of an OpenAPI call that a script receives as exceptions.

[INPUT]
- (none)

[OUTPUT]
- OpenAPICallError: the call produced no usable response (refused by the host, too large, or never answered)
- OpenAPIHttpError: the service answered with a status of 300 or more; carries the status and the parsed body

[POS]
The structured call of ``OpenAPIExecutor`` raises instead of returning error text, so a script that gets a value back
always holds the service's data, never an error message that looks like data.
"""

from __future__ import annotations

import json

_BODY_EXCERPT_CHARS = 2000
"""Longest response body quoted in an error message; the full body stays on ``OpenAPIHttpError.body``."""


class OpenAPICallError(Exception):
    """A call that did not reach a usable response."""


class OpenAPIHttpError(OpenAPICallError):
    """The service answered with a status of 300 or more (redirects are never followed, so a 3xx is an answer too).

    The message starts with ``HTTP <status>`` and quotes the body, so the text a script prints carries the same facts
    as the attributes.
    """

    def __init__(self, status: int, reason: str, body: object) -> None:
        self.status = status
        self.reason = reason
        self.body = body
        super().__init__(_message(status, reason, body))


def _message(status: int, reason: str, body: object) -> str:
    head = f"HTTP {status} {reason}".rstrip()
    if body is None or body == "":
        return head
    quoted = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(quoted) > _BODY_EXCERPT_CHARS:
        quoted = f"{quoted[:_BODY_EXCERPT_CHARS]}... ({len(quoted)} chars)"
    return f"{head}: {quoted}"
