"""@input: http.server, json, threading (stdlib), app.core.channel_bridge (user configs, search config parser), cdp_chat.support (config store of the E2E stack, read when a stack is pinned)
@output: KEY, SERVED_KEY, SERVED_TITLE, RefusingSearchProvider, ServingSearchProvider, EmptySearchProvider (url, tokens), search_services, route_search_through, pin_search_through
@pos: [T] Brave-shaped search APIs on loopback: one refuses every request the way Brave refuses a key it does not accept, one answers every request with a result, one answers every request with no result. A test puts them in the user's search chain, in process through route_search_through or in a running backend through pin_search_through (which saves search_services as its searchServices setting), and runs a real agent through them; or points a configuration at one by its url and verifies it.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from typing import Self

from app.core.channel_bridge.config_loader import UserConfigs
from app.core.channel_bridge.config_parsers import extract_active_search_config

KEY = "brave-key-the-provider-refuses"
SERVED_KEY = "brave-key-the-provider-serves"
SERVED_TITLE = "Chip makers report a record quarter"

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
_SERVED = json.dumps(
    {"web": {"results": [{"title": SERVED_TITLE, "url": "https://example.com/headline", "description": "Demand for AI chips."}]}}
).encode()
_EMPTY = json.dumps({"web": {"results": []}}).encode()


class _BraveStandIn:
    """``GET /res/v1/web/search`` on loopback, answered with one fixed status and body.

    ``tokens`` lists the subscription token of every request that reached it, in order, so its length is how many
    times the provider was asked.
    """

    def __init__(self, status: int, body: bytes, key: str, config_id: str) -> None:
        tokens: list[str] = []

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                tokens.append(self.headers.get("X-Subscription-Token", ""))
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: object) -> None:
                return

        self.tokens = tokens
        self._key = key
        self._config_id = config_id
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}/res/v1/web/search"

    def config(self, priority: int) -> dict[str, object]:
        """The entry of the ``searchServices`` setting that makes Brave at this provider, with its key, one of the user's providers."""
        return {
            "id": self._config_id,
            "enabled": True,
            "priority": priority,
            "search_service": "brave",
            "api_key": self._key,
            "api_base": self.url,
            "createdAt": 1,
        }

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


class RefusingSearchProvider(_BraveStandIn):
    """Turns every request away with Brave's refusal of an unknown token; ``KEY`` is the key it refuses."""

    def __init__(self) -> None:
        super().__init__(422, _REFUSAL, KEY, "brave-refusing")


class ServingSearchProvider(_BraveStandIn):
    """Answers every request with the one result titled ``SERVED_TITLE``; ``SERVED_KEY`` is the key it accepts."""

    def __init__(self) -> None:
        super().__init__(200, _SERVED, SERVED_KEY, "brave-serving")


class EmptySearchProvider(_BraveStandIn):
    """Answers every request with no result: a search that works and finds nothing; ``SERVED_KEY`` is the key it accepts."""

    def __init__(self) -> None:
        super().__init__(200, _EMPTY, SERVED_KEY, "brave-empty")


def search_services(*providers: _BraveStandIn) -> dict[str, object]:
    """The ``searchServices`` setting that makes ``providers`` the user's search chain, the first the highest priority."""
    return {"searchServiceConfigs": [provider.config(priority) for priority, provider in enumerate(providers, start=1)]}


def route_search_through(configs: UserConfigs, *providers: _BraveStandIn) -> None:
    """Make ``providers`` the user's search chain, through the parser a real saved setting goes through."""
    configs.search_cfg = extract_active_search_config(search_services(*providers))
    configs.search_is_user_configured = True


def pin_search_through(api_url: str, provider: _BraveStandIn) -> None:
    """Save ``provider`` as the only search service of the E2E stack at ``api_url``, unless its first one already is it.

    The page's own settings sync may write its copy back, so a test pins again right before it sends.
    """
    from cdp_chat.support import fetch_config_value, put_config_value  # only the E2E tests put scripts/dev/lib on the path

    configs = fetch_config_value("searchServices", api_url=api_url).get("searchServiceConfigs")
    first = configs[0] if isinstance(configs, list) and configs else None
    if not (isinstance(first, dict) and first.get("api_base") == provider.url):
        put_config_value("searchServices", search_services(provider), api_url=api_url)
