"""The one record of the ACP SDK's logging that is not a failure: a notification that no route of the client handles.

[INPUT]
- acp::RequestError (POS: ACP SDK JSON-RPC error; imported when the filter is installed, the SDK is an optional extra)

[OUTPUT]
- quiet_vendor_notifications: stop the SDK from logging a notification the client has no route for as an ERROR with a stack trace

[POS]
An agent may send notifications of its own: Qwen sends ``qwen/notify/session/goal-changed`` and
``qwen/notify/session/last-user-prompt`` every turn. The SDK answers a notification that has no route, outside the ``_``
extension namespace, with the JSON-RPC error "method not found", and because a notification has no reply it logs that
error on the root logger at ERROR, stack trace included. The turn is not affected, and ERROR is kept for failures that
need a person, so the record is dropped and a DEBUG line names the method. Every other exception a notification handler
raises, a malformed ``session/update`` for one, is logged as the SDK logs it.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from acp import RequestError

logger = logging.getLogger(__name__)

# What ``acp.connection.Connection._run_notification`` logs, on the root logger, for each exception a handler raises.
_NOTIFICATION_FAILED = "Unhandled error while handling notification"
# JSON-RPC 2.0: the code of "method not found".
_METHOD_NOT_FOUND = -32601


class _VendorNotificationFilter(logging.Filter):
    """Drops the SDK's record of a notification that has no route; every other record passes."""

    def __init__(self, request_error: type[RequestError]) -> None:
        super().__init__()
        self._request_error = request_error

    def filter(self, record: logging.LogRecord) -> bool:
        if not (isinstance(record.msg, str) and record.msg.startswith(_NOTIFICATION_FAILED) and record.exc_info):
            return True
        error = record.exc_info[1]
        if not (isinstance(error, self._request_error) and error.code == _METHOD_NOT_FOUND):
            return True
        data = error.data if isinstance(error.data, dict) else {}
        logger.debug("acp_vendor_notification_ignored method=%s", data.get("method"))
        return False


def quiet_vendor_notifications() -> None:
    """Install the filter on the root logger, where the SDK logs; once per process, however many connections open."""
    from acp import RequestError

    root = logging.getLogger()
    if not any(isinstance(installed, _VendorNotificationFilter) for installed in root.filters):
        root.addFilter(_VendorNotificationFilter(RequestError))
