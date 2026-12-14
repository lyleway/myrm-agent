"""The sandbox's network rule judges the socket an event concerns, not the shape of the address the event carries.

A local AF_UNIX socket is the channel from a script to the host's tool server, so it stays open with the network off
whatever the event holds: a connected socket's ``sendmsg`` has no address at all, and that is the call through which a
request too large for the socket's buffer is written. Every other protocol family is network.
"""

from __future__ import annotations

import _ctypes
import ctypes
import json
import socket
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import patch

import pytest

from myrm_agent_harness.toolkits.code_execution.security.audit_sandbox import (
    SecurityError,
    get_audit_hook_source_code,
    install,
)

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="Windows reaches the host's tool server over loopback TCP, not AF_UNIX"
)

AuditHook = Callable[[str, tuple[object, ...]], None]

SOCKET_EVENTS = ("socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg")

# install() stubs ctypes in sys.modules for the whole process; later tests need the real modules back.
_REAL_CTYPES_MODULES = {"ctypes": ctypes, "_ctypes": _ctypes}

_NETWORK_SOCKETS = {
    "tcp": (socket.AF_INET, socket.SOCK_STREAM),
    "udp": (socket.AF_INET, socket.SOCK_DGRAM),
    "tcp6": (socket.AF_INET6, socket.SOCK_STREAM),
}


@pytest.fixture(autouse=True)
def _restore_ctypes_modules() -> Iterator[None]:
    yield
    sys.modules.update(_REAL_CTYPES_MODULES)


def _captured_hook(workspace: Path, *, allow_network: bool, allowed_hosts: frozenset[str] | None = None) -> AuditHook:
    captured: list[AuditHook] = []
    with patch("sys.addaudithook", side_effect=captured.append):
        install(str(workspace), allow_network=allow_network, allowed_hosts=allowed_hosts)
    return captured[0]


@pytest.fixture
def offline(tmp_path: Path) -> AuditHook:
    return _captured_hook(tmp_path, allow_network=False)


@pytest.fixture
def online(tmp_path: Path) -> AuditHook:
    return _captured_hook(tmp_path, allow_network=True, allowed_hosts=frozenset({"api.github.com"}))


@pytest.fixture
def local_socket() -> Iterator[socket.socket]:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        yield sock


@pytest.fixture(params=sorted(_NETWORK_SOCKETS))
def network_socket(request: pytest.FixtureRequest) -> Iterator[socket.socket]:
    family, kind = _NETWORK_SOCKETS[request.param]
    try:
        sock = socket.socket(family, kind)
    except OSError:
        pytest.skip(f"{request.param} sockets are unavailable on this host")
    with sock:
        yield sock


@pytest.mark.parametrize("event", SOCKET_EVENTS)
@pytest.mark.parametrize(
    "address",
    [
        pytest.param("/tmp/mcp.sock", id="path"),
        pytest.param(b"/tmp/mcp.sock", id="bytes-path"),
        pytest.param(None, id="no-address"),
    ],
)
def test_a_local_socket_passes_with_the_network_off(
    offline: AuditHook, local_socket: socket.socket, event: str, address: str | bytes | None
) -> None:
    offline(event, (local_socket, address))


@pytest.mark.parametrize("event", SOCKET_EVENTS)
@pytest.mark.parametrize(
    "address",
    [
        pytest.param(("127.0.0.1", 80), id="host-port"),
        pytest.param("/tmp/mcp.sock", id="path-shaped"),
        pytest.param(None, id="no-address"),
    ],
)
def test_a_network_socket_is_refused_with_the_network_off(
    offline: AuditHook, network_socket: socket.socket, event: str, address: tuple[str, int] | str | None
) -> None:
    with pytest.raises(SecurityError, match="Network access is blocked by sandbox policy"):
        offline(event, (network_socket, address))


def test_a_socket_subclass_cannot_claim_the_local_family(offline: AuditHook) -> None:
    class Impostor(socket.socket):
        family = property(lambda self: socket.AF_UNIX)

    with Impostor(socket.AF_INET, socket.SOCK_STREAM) as impostor:
        assert impostor.family == socket.AF_UNIX
        with pytest.raises(SecurityError, match="Network access is blocked by sandbox policy"):
            offline("socket.connect", (impostor, ("127.0.0.1", 80)))


@pytest.mark.parametrize("event", SOCKET_EVENTS)
@pytest.mark.parametrize(
    "args",
    [
        pytest.param((), id="no-args"),
        pytest.param((None, "/tmp/mcp.sock"), id="none"),
        pytest.param((object(), "/tmp/mcp.sock"), id="object"),
        pytest.param(("/tmp/mcp.sock",), id="path-only"),
        pytest.param((("127.0.0.1", 80),), id="address-only"),
    ],
)
def test_an_event_without_a_socket_is_refused_with_the_network_off(
    offline: AuditHook, event: str, args: tuple[object, ...]
) -> None:
    with pytest.raises(SecurityError, match="Network access is blocked by sandbox policy"):
        offline(event, args)


def test_the_host_allow_list_still_judges_network_sockets_with_the_network_on(
    online: AuditHook, local_socket: socket.socket, network_socket: socket.socket
) -> None:
    online("socket.connect", (local_socket, "/tmp/mcp.sock"))
    online("socket.sendmsg", (local_socket, None))
    online("socket.connect", (network_socket, ("api.github.com", 443)))
    with pytest.raises(SecurityError, match=r"Network access to 'evil\.com' is blocked"):
        online("socket.connect", (network_socket, ("evil.com", 80)))


# Runs in a child interpreter with the hook source exactly as the execution wrapper inlines it, so the events are the
# ones CPython raises, not the ones a test would build.
_CHILD_PRELUDE = "import asyncio, json, os, socket, sys\n"
_CHILD_BODY = """
install(os.getcwd(), allow_network=False)

REQUEST_SIZE = 8 * 1024 * 1024  # far more than one write takes, so asyncio buffers the rest and flushes it later


async def answer_with_the_size(reader, writer):
    size = int.from_bytes(await reader.readexactly(4), "big")
    body = await reader.readexactly(size)
    writer.write(len(body).to_bytes(4, "big"))
    await writer.drain()
    writer.close()


async def send_a_large_request():
    server = await asyncio.start_unix_server(answer_with_the_size, "tool.sock")
    reader, writer = await asyncio.open_unix_connection("tool.sock")
    writer.write(REQUEST_SIZE.to_bytes(4, "big") + b"x" * REQUEST_SIZE)
    await writer.drain()
    answer = int.from_bytes(await reader.readexactly(4), "big")
    writer.close()
    await writer.wait_closed()
    server.close()
    await server.wait_closed()
    return answer


class Impostor(socket.socket):
    family = property(lambda self: socket.AF_UNIX)


def refused(connect):
    try:
        connect()
    except SecurityError:
        return True
    except OSError:
        return False
    return False


with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp, Impostor(socket.AF_INET, socket.SOCK_STREAM) as fake:
    print(json.dumps({
        "large_request_answer": asyncio.run(send_a_large_request()),
        "tcp_refused": refused(lambda: tcp.connect(("127.0.0.1", 9))),
        "impostor_refused": refused(lambda: fake.connect(("127.0.0.1", 9))),
    }))
"""


def test_the_inlined_hook_lets_a_large_request_through_and_still_refuses_the_network(tmp_path: Path) -> None:
    script = _CHILD_PRELUDE + get_audit_hook_source_code() + _CHILD_BODY

    run = subprocess.run(
        [sys.executable, "-c", script], cwd=tmp_path, capture_output=True, text=True, timeout=60, check=False
    )

    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {
        "large_request_answer": 8 * 1024 * 1024,
        "tcp_refused": True,
        "impostor_refused": True,
    }
