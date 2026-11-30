"""Relay settings and their command-line/environment source.

[INPUT]
- (stdlib only)

[OUTPUT]
- RelayConfig: the validated settings one relay process runs with
- ConfigError: a setting the operator must fix before the relay starts
- parse_args: build a RelayConfig from argv and the environment

[POS]
Tokens are the relay's only credential, so a weak or missing one is refused at start instead of discovered later.
The limits bound what one phone or one daemon can make the relay hold in memory.
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

TOKEN_ENV = "MYRM_RELAY_TOKEN"
MIN_TOKEN_CHARS = 24
DEFAULT_MAX_REQUEST_BYTES = 16 * 1024 * 1024
DEFAULT_MAX_STREAMS_PER_DEVICE = 64
DEFAULT_MAX_STREAMS_TOTAL = 1024
DEFAULT_MAX_HEADER_BYTES = 16 * 1024
DEFAULT_HEAD_TIMEOUT_SECONDS = 120.0
DEFAULT_IDLE_TIMEOUT_SECONDS = 300.0


class ConfigError(ValueError):
    """The operator's settings cannot run a relay."""


@dataclass(frozen=True, slots=True)
class RelayConfig:
    tokens: tuple[str, ...]
    host: str = "0.0.0.0"  # noqa: S104 - a relay exists to be reached from outside; the container publishes the port
    port: int = 8787
    forwarded_allow_ips: str = "127.0.0.1"
    ssl_certfile: str | None = None
    ssl_keyfile: str | None = None
    max_request_bytes: int = DEFAULT_MAX_REQUEST_BYTES
    max_streams_per_device: int = DEFAULT_MAX_STREAMS_PER_DEVICE
    max_streams_total: int = DEFAULT_MAX_STREAMS_TOTAL
    max_header_bytes: int = DEFAULT_MAX_HEADER_BYTES
    head_timeout_seconds: float = DEFAULT_HEAD_TIMEOUT_SECONDS
    idle_timeout_seconds: float = DEFAULT_IDLE_TIMEOUT_SECONDS
    access_log: bool = False

    def __post_init__(self) -> None:
        if not self.tokens:
            raise ConfigError(f"No token configured; set {TOKEN_ENV} or pass --token-file")
        for token in self.tokens:
            if len(token) < MIN_TOKEN_CHARS:
                raise ConfigError(
                    f"Tokens must be at least {MIN_TOKEN_CHARS} characters; generate one with 'openssl rand -hex 32'"
                )
        if (self.ssl_certfile is None) != (self.ssl_keyfile is None):
            raise ConfigError("--ssl-certfile and --ssl-keyfile must be given together")


def _tokens(raw: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in raw.replace("\n", ",").split(",") if part.strip())


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="myrm-agent-relay",
        description="Relay that lets a paired phone reach a Myrm desktop without opening a port on it.",
    )
    parser.add_argument("--host", default="0.0.0.0", help="Interface to listen on")  # noqa: S104
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument(
        "--token-file", type=Path, help="File with one or more daemon tokens (comma or newline separated)"
    )
    parser.add_argument(
        "--forwarded-allow-ips",
        default="127.0.0.1",
        help="Reverse proxies whose X-Forwarded-For/-Proto the relay trusts ('*' for all)",
    )
    parser.add_argument("--ssl-certfile")
    parser.add_argument("--ssl-keyfile")
    parser.add_argument("--max-request-bytes", type=int, default=DEFAULT_MAX_REQUEST_BYTES)
    parser.add_argument("--max-streams-per-device", type=int, default=DEFAULT_MAX_STREAMS_PER_DEVICE)
    parser.add_argument("--head-timeout", type=float, default=DEFAULT_HEAD_TIMEOUT_SECONDS)
    parser.add_argument("--idle-timeout", type=float, default=DEFAULT_IDLE_TIMEOUT_SECONDS)
    parser.add_argument("--access-log", action="store_true", help="Log every request line (off: paths carry chat ids)")
    return parser


def parse_args(argv: Sequence[str], environ: Mapping[str, str] | None = None) -> RelayConfig:
    env = os.environ if environ is None else environ
    args = _parser().parse_args(argv)
    raw_tokens = env.get(TOKEN_ENV, "")
    if args.token_file is not None:
        try:
            raw_tokens = f"{raw_tokens},{args.token_file.read_text(encoding='utf-8')}"
        except OSError as exc:
            raise ConfigError(f"Cannot read --token-file: {exc.strerror}") from exc
    return RelayConfig(
        tokens=_tokens(raw_tokens),
        host=args.host,
        port=args.port,
        forwarded_allow_ips=args.forwarded_allow_ips,
        ssl_certfile=args.ssl_certfile,
        ssl_keyfile=args.ssl_keyfile,
        max_request_bytes=args.max_request_bytes,
        max_streams_per_device=args.max_streams_per_device,
        head_timeout_seconds=args.head_timeout,
        idle_timeout_seconds=args.idle_timeout,
        access_log=args.access_log,
    )
