"""AuthMiddleware integration tests for mobile pair tokens on remote-exposed paths.

The app runs the layers a request meets in production order: E2EE (opens the sealed pair header), then AuthMiddleware,
then routes that report who the request was admitted as.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import FastAPI, Request
from starlette.responses import JSONResponse
from starlette.testclient import TestClient

from app.config.deploy_mode import get_deploy_mode
from app.config.settings import settings
from app.middleware.auth import AuthMiddleware
from app.middleware.e2ee import E2EEMiddleware
from app.remote_access.pairing import MOBILE_HUB_LIST_PURPOSE, create_pairing_token
from tests.support.sealed_phone import TUNNEL_HOST, SealedPhone, serve_handshake

_SESSIONS = "/api/v1/remote-access/mobile/sessions"
_ATTACH_A = "/api/v1/agents/chat/chat-a/attach"
_ATTACH_B = "/api/v1/agents/chat/chat-b/attach"


@pytest.fixture(autouse=True)
def _local_remote_webui(tmp_path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("DEPLOY_MODE", "local")
    monkeypatch.setenv("WEBUI_MODE", "true")
    monkeypatch.setenv("WEBUI_REMOTE_MODE", "true")
    monkeypatch.setattr(settings.database, "state_dir", str(tmp_path))
    get_deploy_mode.cache_clear()
    from app.platform_utils.deployment_capabilities import _reset_capabilities_cache_for_testing

    _reset_capabilities_cache_for_testing()
    yield
    get_deploy_mode.cache_clear()
    _reset_capabilities_cache_for_testing()


def _build_app() -> FastAPI:
    app = FastAPI()
    serve_handshake(app)

    @app.get(_SESSIONS)
    async def mobile_sessions(request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "user_id": getattr(request.state, "user_id", None),
                "trust_zone": getattr(request.state, "trust_zone", None),
            }
        )

    @app.get("/api/v1/agents/chat/{chat_id}/attach")
    async def attach(request: Request, chat_id: str) -> JSONResponse:
        return JSONResponse(
            {
                "user_id": getattr(request.state, "user_id", None),
                "chat_id": chat_id,
            }
        )

    app.add_middleware(AuthMiddleware)
    app.add_middleware(E2EEMiddleware)
    return app


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(_build_app(), client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def test_auth_middleware_accepts_a_sealed_hub_pair_on_mobile_sessions(client: TestClient) -> None:
    token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)

    status, body = SealedPhone(client).call("GET", _SESSIONS, token)

    assert status == 200
    assert body == {"user_id": "local-user", "trust_zone": "remote_exposed"}


def test_auth_middleware_rejects_missing_pair_on_mobile_sessions(client: TestClient) -> None:
    assert client.get(_SESSIONS, headers=TUNNEL_HOST).status_code == 401
    assert SealedPhone(client).call("GET", _SESSIONS)[0] == 401


@pytest.mark.parametrize("carrier", ["header", "query"])
def test_auth_middleware_rejects_a_hub_pair_outside_the_sealed_channel(client: TestClient, carrier: str) -> None:
    token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)
    url = f"{_SESSIONS}?pair={token}" if carrier == "query" else _SESSIONS
    headers = {**TUNNEL_HOST, **({"X-Pair-Token": token} if carrier == "header" else {})}

    assert client.get(url, headers=headers).status_code == 401


def test_auth_middleware_rejects_scoped_pair_on_other_chat_attach(client: TestClient) -> None:
    token = create_pairing_token(chat_id="chat-a", purpose="mobile_hub")

    assert SealedPhone(client).call("GET", _ATTACH_B, token)[0] == 401


def test_auth_middleware_rejects_hub_list_pair_on_attach(client: TestClient) -> None:
    token = create_pairing_token(purpose=MOBILE_HUB_LIST_PURPOSE)

    assert SealedPhone(client).call("GET", _ATTACH_A, token)[0] == 401


def test_auth_middleware_accepts_scoped_pair_on_matching_chat_attach(client: TestClient) -> None:
    token = create_pairing_token(chat_id="chat-a", purpose="mobile_hub")

    status, body = SealedPhone(client).call("GET", _ATTACH_A, token)

    assert status == 200
    assert body == {"user_id": "local-user", "chat_id": "chat-a"}
