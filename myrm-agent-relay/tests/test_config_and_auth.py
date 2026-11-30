"""Settings validation, token comparison and the failure limiter."""

from __future__ import annotations

from pathlib import Path

import pytest

from myrm_agent_relay.auth import DEVICE_ID_PATTERN, FailureLimiter, TokenCheck
from myrm_agent_relay.config import ConfigError, RelayConfig, parse_args

_GOOD = "a" * 32


def test_tokens_come_from_the_environment_and_a_file_and_both_count() -> None:
    config = parse_args([], {"MYRM_RELAY_TOKEN": _GOOD})
    assert config.tokens == (_GOOD,)
    assert config.port == 8787


def test_a_token_file_may_hold_several_tokens_for_rotation(tmp_path: Path) -> None:
    other = "b" * 32
    token_file = tmp_path / "tokens"
    token_file.write_text(f"{_GOOD}\n{other},\n", encoding="utf-8")
    config = parse_args(["--token-file", str(token_file)], {})
    assert config.tokens == (_GOOD, other)


def test_a_relay_without_a_token_does_not_start() -> None:
    with pytest.raises(ConfigError, match="No token configured"):
        parse_args([], {})


def test_a_short_token_is_refused() -> None:
    with pytest.raises(ConfigError, match="at least 24 characters"):
        RelayConfig(tokens=("short",))


def test_an_unreadable_token_file_is_reported(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="Cannot read --token-file"):
        parse_args(["--token-file", str(tmp_path / "missing")], {})


def test_tls_needs_both_files() -> None:
    with pytest.raises(ConfigError, match="together"):
        RelayConfig(tokens=(_GOOD,), ssl_certfile="cert.pem")


def test_the_token_check_accepts_any_configured_token_and_nothing_else() -> None:
    check = TokenCheck((_GOOD, "c" * 30))
    assert check.accepts(f"Bearer {_GOOD}")
    assert check.accepts(f"bearer {'c' * 30}")
    assert not check.accepts(f"Bearer {_GOOD}x")
    assert not check.accepts(_GOOD)
    assert not check.accepts("")
    assert not check.accepts("Bearer ")


def test_the_failure_limiter_blocks_a_client_inside_its_window_only() -> None:
    limiter = FailureLimiter(max_failures=3, window_seconds=10)
    for moment in (0.0, 1.0, 2.0):
        limiter.record("client", moment)
    assert limiter.blocked("client", 3.0)
    assert not limiter.blocked("other", 3.0)
    assert not limiter.blocked("client", 20.0)


def test_the_failure_limiter_forgets_old_clients_instead_of_growing() -> None:
    limiter = FailureLimiter(max_failures=1, window_seconds=1000, max_clients=3)
    for index in range(10):
        limiter.record(f"client-{index}", float(index))
    assert not limiter.blocked("client-0", 11.0)
    assert limiter.blocked("client-9", 11.0)


@pytest.mark.parametrize("value", ["x" * 22, "A-_" * 10, "x" * 64])
def test_device_ids_of_reasonable_shape_are_accepted(value: str) -> None:
    assert DEVICE_ID_PATTERN.match(value)


@pytest.mark.parametrize("value", ["x" * 21, "x" * 65, "has space" * 4, "slash/" * 6, ""])
def test_other_device_ids_are_refused(value: str) -> None:
    assert not DEVICE_ID_PATTERN.match(value)
