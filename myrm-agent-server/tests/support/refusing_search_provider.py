"""@input: http.server, json, threading (stdlib), app.core.channel_bridge (user configs, search config parser)
@output: KEY, RefusingSearchProvider (url, tokens, search_services), route_search_through
@pos: [T] A Brave-shaped search API on loopback that refuses every request the way Brave refuses a key it does not accept, so a test runs a real agent through a search key the provider turns down: in-process through route_search_through, or through a running backend by saving search_services as its searchServices setting.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType

from app.core.channel_bridge.config_loader import UserConfigs
from app.core.channel_bridge.config_parsers import extract_active_search_config

KEY = "brave-key-the-provider-refuses"

# What Brave answers an unknown subscription token with: HTTP 422 and this body, recorded from the live API.
_REFUSAL = json.dumps(
    {
        "error": {
            "code": "SUBSCRIPTION_TOKEN_INVALID",
            "detail": "The provided subscription token is invalid.",
            "meta": {"component": "authentication"},
            "status": 422,
        },
        "type": "ErrorResponse",
    }
).encode()


class RefusingSearchProvider:
    """``GET /res/v1/web/search``, always answered with Brave's refusal of an unknown token.

    ``tokens`` lists the subscription token of every request that reached it, in order, so its length is how many
    times the provider was asked.
    """

    def __init__(self) -> None:
        tokens: list[str] = []

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                tokens.append(self.headers.get("X-Subscription-Token", ""))
                self.send_response(422)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(_REFUSAL)))
                self.end_headers()
                self.wfile.write(_REFUSAL)

            def log_message(self, *_args: object) -> None:
                return

        self.tokens = tokens
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}/res/v1/web/search"

    @property
    def search_services(self) -> dict[str, object]:
        """The ``searchServices`` setting that makes Brave at this provider, with a key it refuses, the user's only search service."""
        return {
            "searchServiceConfigs": [
                {
                    "id": "brave-primary",
                    "enabled": True,
                    "priority": 1,
                    "search_service": "brave",
                    "api_key": KEY,
                    "api_base": self.url,
                    "createdAt": 1,
                }
            ]
        }

    def __enter__(self) -> RefusingSearchProvider:
        self._thread.start()
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


def route_search_through(configs: UserConfigs, provider: RefusingSearchProvider) -> None:
    """Make Brave at ``provider``, with a key it will refuse, the user's only search service."""
    configs.search_cfg = extract_active_search_config(provider.search_services)
    configs.search_is_user_configured = True
