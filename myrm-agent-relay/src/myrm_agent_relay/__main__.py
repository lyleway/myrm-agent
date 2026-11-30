"""Command line entry: ``python -m myrm_agent_relay``.

[INPUT]
- myrm_agent_relay.config (POS: argv and environment to validated settings)
- myrm_agent_relay.asgi::RelayApp (POS: the application)

[OUTPUT]
- main: start the relay under uvicorn; exit code 2 for settings that cannot run a relay

[POS]
uvicorn is configured here and nowhere else: the WebSocket message limit and the ping interval are part of the wire
contract with the connector, and the access log stays off unless asked for because request paths carry chat ids.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Sequence

import uvicorn

from myrm_agent_relay.asgi import RelayApp
from myrm_agent_relay.config import ConfigError, parse_args
from myrm_agent_relay.protocol import MAX_MESSAGE_BYTES

_PING_SECONDS = 20.0


def main(argv: Sequence[str] | None = None) -> int:
    try:
        config = parse_args(sys.argv[1:] if argv is None else argv)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    uvicorn.run(
        RelayApp(config),
        host=config.host,
        port=config.port,
        ws_max_size=MAX_MESSAGE_BYTES,
        ws_ping_interval=_PING_SECONDS,
        ws_ping_timeout=_PING_SECONDS,
        proxy_headers=True,
        forwarded_allow_ips=config.forwarded_allow_ips,
        access_log=config.access_log,
        server_header=False,
        ssl_certfile=config.ssl_certfile,
        ssl_keyfile=config.ssl_keyfile,
        timeout_keep_alive=30,
        lifespan="on",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
