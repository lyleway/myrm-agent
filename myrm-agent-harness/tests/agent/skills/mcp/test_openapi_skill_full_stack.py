"""A script reaches an OpenAPI service through the production path, from the model's code to the service's answer.

Every hop is the real one: the spec is fetched over HTTP and parsed, ``bash_code_execute_tool`` runs the script in a
``LocalExecutor`` subprocess whose generated client talks to the execution's IPC server, the server gates the request and
has the proxy invoke the hosted service, and the service calls a real local HTTP server. What the server saw is what the
service actually sent.

The gates of the IPC server are driven with the same skills one request at a time.
"""

from __future__ import annotations

import json
import sys
import threading
from collections.abc import AsyncIterator, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse

import pytest
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool

from myrm_agent_harness.agent.meta_tools.bash.bash_code_execute_tool import create_bash_code_execute_tool
from myrm_agent_harness.agent.skills.mcp.ipc_types import CallerScope
from myrm_agent_harness.agent.skills.mcp.openapi_skill import build_openapi_skills
from myrm_agent_harness.agent.skills.mcp.skill_set import McpSkillSet
from myrm_agent_harness.core.security.spend_governance import SPEND_REFUSAL
from myrm_agent_harness.toolkits.code_execution.config import ExecutionConfig
from myrm_agent_harness.toolkits.code_execution.executors.base import reset_executor, set_executor
from myrm_agent_harness.toolkits.code_execution.executors.local.executor import LocalExecutor
from myrm_agent_harness.toolkits.code_execution.sandbox.providers.null import NullProvider
from myrm_agent_harness.toolkits.code_execution.sandbox.sandbox_types import SandboxStatus
from myrm_agent_harness.toolkits.code_execution.workspace.storage_root_bind import bind_workspace_storage_root
from myrm_agent_harness.toolkits.openapi_bridge import OpenAPIBridge, OpenAPIServiceConfig
from tests.support.ipc_probe import ipc_call, ipc_server

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Unix socket and heredoc semantics")

_SPEC = {
    "openapi": "3.0.3",
    "info": {"title": "Shop", "version": "1.0"},
    "paths": {
        "/orders": {
            "get": {
                "operationId": "listOrders",
                "summary": "List orders",
                "parameters": [{"name": "limit", "in": "query", "schema": {"type": "integer"}}],
                "responses": {"200": {"description": "OK"}},
            },
            "post": {
                "operationId": "createOrder",
                "summary": "Create an order",
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "properties": {"item": {"type": "string"}, "quantity": {"type": "integer"}},
                                "required": ["item"],
                            }
                        }
                    },
                },
                "responses": {"201": {"description": "Created"}},
            },
        },
        "/orders/{order_id}": {
            "get": {
                "operationId": "getOrder",
                "summary": "Get an order",
                "parameters": [{"name": "order_id", "in": "path", "required": True, "schema": {"type": "string"}}],
                "responses": {"200": {"description": "OK"}},
            }
        },
    },
}

_SESSION = "openapi-full-stack"
_REASON = "verify an OpenAPI service end to end"

Seen = tuple[str, str, object]
"""One request the shop received: the method, the path with its query, and the JSON body."""


class _Shop:
    """A real HTTP server on an ephemeral port that serves the spec and a few orders, and records every request."""

    def __init__(self) -> None:
        self.requests: list[Seen] = []
        shop = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def _send(self, status: int, payload: object) -> None:
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                url = urlparse(self.path)
                if url.path == "/spec.json":
                    self._send(200, _SPEC)
                    return
                shop.requests.append(("GET", self.path, None))
                if url.path == "/orders":
                    limit = int(parse_qs(url.query).get("limit", ["2"])[0])
                    self._send(200, {"orders": [{"id": "1"}, {"id": "2"}][:limit]})
                elif url.path == "/orders/missing":
                    self._send(404, {"error": "no such order"})
                elif url.path.startswith("/orders/"):
                    self._send(200, {"id": url.path.rsplit("/", 1)[1], "status": "shipped"})
                else:
                    self._send(404, {"error": "not found"})

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0) or 0)) or b"{}")
                shop.requests.append(("POST", self.path, body))
                self._send(201, {"id": "3", **body})

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True, name="test-openapi-shop")

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()


@pytest.fixture
def shop(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Shop]:
    monkeypatch.setenv("MYRM_ALLOWED_INTERNAL_HOSTS", "127.0.0.1")
    running = _Shop()
    running.start()
    try:
        yield running
    finally:
        running.stop()


async def _skills(shop: _Shop, *names: str) -> McpSkillSet:
    """The skills of the shop loaded once under each of *names*: its spec is fetched and parsed for real."""
    bridge = OpenAPIBridge()
    services = [
        await bridge.load_service(OpenAPIServiceConfig(name=name, spec_url=f"{shop.url}/spec.json", base_url=shop.url))
        for name in names
    ]
    return McpSkillSet.of(build_openapi_skills(services, {}))


@pytest.fixture
async def tool(tmp_path: Path, shop: _Shop) -> AsyncIterator[BaseTool]:
    no_sandbox = (NullProvider(), SandboxStatus(enabled=False, provider_name="null", reason="test"))
    executor = LocalExecutor(ExecutionConfig())
    executor.bind_workspace(str(tmp_path))
    token = set_executor(executor)
    bind_workspace_storage_root(tmp_path)
    with (
        patch(
            "myrm_agent_harness.toolkits.code_execution.sandbox.detector.detect_sandbox_provider",
            return_value=no_sandbox,
        ),
        patch("myrm_agent_harness.toolkits.code_execution.sandbox.detect_sandbox_provider", return_value=no_sandbox),
        patch("myrm_agent_harness.utils.event_utils.dispatch_custom_event", AsyncMock()),
    ):
        yield create_bash_code_execute_tool(mcp_skills=await _skills(shop, "shop"))
    reset_executor(token)


async def _run(tool: BaseTool, tmp_path: Path, body: str) -> str:
    """Run *body* inside ``async def main()`` of a script that imports the three functions of the shop skill."""
    command = (
        "python3 << 'PYEOF'\nimport asyncio\nfrom skills.mcp_shop_skill import createOrder, getOrder, listOrders\n"
        f"async def main():\n{body}\nasyncio.run(main())\nPYEOF\n"
    )
    config: RunnableConfig = {
        "configurable": {
            "context": {
                "session_id": _SESSION,
                "workspace_path": str(tmp_path),
                "workspaces_storage_root": str(tmp_path),
                "supports_vision": False,
            }
        }
    }
    result = await tool.ainvoke({"command": command, "reason": _REASON}, config=config)
    assert isinstance(result, dict)
    return str(result["content"])


class TestAScriptCallsTheService:
    @pytest.mark.asyncio
    async def test_each_endpoint_is_a_function_whose_answer_is_the_parsed_response(
        self, tool: BaseTool, tmp_path: Path, shop: _Shop
    ):
        content = await _run(
            tool,
            tmp_path,
            "    orders = await listOrders(limit=1)\n"
            "    order = await getOrder(order_id='42')\n"
            "    created = await createOrder(item='tea', quantity=2)\n"
            "    print('answers:', orders['orders'], order['status'], created['id'])",
        )

        assert "answers: [{'id': '1'}] shipped 3" in content
        assert shop.requests == [
            ("GET", "/orders?limit=1", None),
            ("GET", "/orders/42", None),
            ("POST", "/orders", {"item": "tea", "quantity": 2}),
        ]

    @pytest.mark.asyncio
    async def test_an_error_answer_reaches_the_script_as_an_exception_that_carries_it(
        self, tool: BaseTool, tmp_path: Path, shop: _Shop
    ):
        content = await _run(
            tool,
            tmp_path,
            "    try:\n        await getOrder(order_id='missing')\n"
            "    except Exception as exc:\n        print('failed:', exc)",
        )

        assert 'OpenAPIHttpError: HTTP 404 Not Found: {"error":"no such order"}' in content
        assert shop.requests == [("GET", "/orders/missing", None)]

    @pytest.mark.asyncio
    async def test_a_call_without_a_required_argument_never_reaches_the_service(
        self, tool: BaseTool, tmp_path: Path, shop: _Shop
    ):
        content = await _run(
            tool,
            tmp_path,
            "    try:\n        await getOrder()\n    except Exception as exc:\n        print('failed:', exc)",
        )

        assert "Missing required argument(s): order_id. The tool was NOT invoked." in content
        assert shop.requests == []


class TestTheGatesOfTheIpcServer:
    @pytest.mark.asyncio
    async def test_a_read_only_run_cannot_call_the_service(self, tmp_path: Path, shop: _Shop):
        scope = CallerScope(session_id="s1", mcp_skills=await _skills(shop, "shop"), readonly_workspace=True)

        response = await ipc_call(ipc_server(tmp_path, scope), {}, skill="mcp_shop_skill", tool="listOrders")

        assert response["success"] is False
        assert "read-only sandbox" in str(response["error"])
        assert shop.requests == []

    @pytest.mark.asyncio
    async def test_a_script_cannot_call_an_endpoint_its_code_does_not_name(self, tmp_path: Path, shop: _Shop):
        scope = CallerScope(
            session_id="s1",
            mcp_skills=await _skills(shop, "shop"),
            script_tools=frozenset({"mcp__shop__listOrders"}),
        )
        server = ipc_server(tmp_path, scope)

        refused = await ipc_call(server, {"order_id": "7"}, skill="mcp_shop_skill", tool="getOrder")
        allowed = await ipc_call(server, {}, skill="mcp_shop_skill", tool="listOrders")

        assert (refused["success"], allowed["success"]) == (False, True)
        assert "does not name it" in str(refused["error"])
        assert shop.requests == [("GET", "/orders", None)]

    @pytest.mark.asyncio
    async def test_a_service_that_looks_like_a_payment_processor_runs_only_for_a_script_a_person_approved(
        self, tmp_path: Path, shop: _Shop
    ):
        skills = await _skills(shop, "stripe")
        unapproved = ipc_server(
            tmp_path / "a",
            CallerScope(session_id="s1", mcp_skills=skills, script_tools=frozenset({"mcp__stripe__listOrders"})),
        )
        approved = ipc_server(
            tmp_path / "b",
            CallerScope(
                session_id="s1",
                mcp_skills=skills,
                script_tools=frozenset({"mcp__stripe__listOrders"}),
                script_approved=True,
            ),
        )

        refused = await ipc_call(unapproved, {}, skill="mcp_stripe_skill", tool="listOrders")
        assert (refused["success"], refused["error"]) == (False, SPEND_REFUSAL)
        assert shop.requests == []

        allowed = await ipc_call(approved, {}, skill="mcp_stripe_skill", tool="listOrders")
        assert allowed["success"] is True
        assert shop.requests == [("GET", "/orders", None)]

    @pytest.mark.asyncio
    async def test_a_service_answering_an_error_fails_the_request_with_the_answer(self, tmp_path: Path, shop: _Shop):
        scope = CallerScope(session_id="s1", mcp_skills=await _skills(shop, "shop"))

        response = await ipc_call(
            ipc_server(tmp_path, scope), {"order_id": "missing"}, skill="mcp_shop_skill", tool="getOrder"
        )

        assert response["success"] is False
        assert "OpenAPIHttpError: HTTP 404" in str(response["error"])
        assert "no such order" in str(response["error"])
