"""The page a one-time link lands on follows the credential state the instance is in (`app/services/webui/entry_link.py`)."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from app.services.webui.temp_token import TempTokenService
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(webui=True)

PASSWORD = "Str0ng!Pass"


async def _create_admin(client: AsyncClient, tokens: TempTokenService) -> None:
    response = await client.post(
        "/webui/auth/setup",
        json={"temp_token": tokens.generate_token(), "username": "admin", "password": PASSWORD},
    )
    assert response.status_code == 200


async def _exchange(client: AsyncClient, token: str) -> int:
    response = await client.post("/webui/auth/token-exchange", json={"temp_token": token})
    return response.status_code


@pytest.mark.asyncio
async def test_link_issued_before_the_admin_exists_lands_on_the_setup_page_that_takes_the_token(
    tokens: TempTokenService,
) -> None:
    """Without an admin there is nothing to sign in to: the login page could only fail to redeem the link."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        issued = (await client.post("/webui/auth/generate-setup-token")).json()

        assert issued == {"temp_token": issued["temp_token"], "entry_path": f"/auth/setup?token={issued['temp_token']}"}
        setup = await client.post(
            "/webui/auth/setup",
            json={"temp_token": issued["temp_token"], "username": "admin", "password": PASSWORD},
        )
        assert setup.status_code == 200


@pytest.mark.asyncio
async def test_link_issued_once_the_admin_exists_lands_on_the_login_page_and_is_redeemed_once(
    tokens: TempTokenService,
) -> None:
    """The setup page only refuses once an admin exists; the login page is the one that redeems the link."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        await _create_admin(client, tokens)

        issued = (await client.post("/webui/auth/generate-setup-token")).json()

        assert issued == {"temp_token": issued["temp_token"], "entry_path": f"/auth/login?token={issued['temp_token']}"}
        assert await _exchange(client, issued["temp_token"]) == 200
        assert await _exchange(client, issued["temp_token"]) == 401
