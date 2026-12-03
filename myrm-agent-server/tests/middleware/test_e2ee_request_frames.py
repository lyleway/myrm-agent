"""E2EE middleware, request side: what a sealed frame is bound to, the pair token a request carries, and how a served
request extends its session. The app is the one ``test_e2ee_request_body.py`` drives."""

from __future__ import annotations

import asyncio
import json

import pytest
import pytest_asyncio
from fastapi import Request

from app.remote_access.e2ee import E2EE_PAIR_CIPHERTEXT_HEADER, E2EE_SESSION_HEADER, FrameKind, get_e2ee_session_store
from tests.support.asgi_exchange import AsgiExchange, run_to_completion
from tests.support.e2ee_browser import E2EEBrowser
from tests.support.e2ee_request_app import CHAT_PATH, PLAIN, STREAM_PATH, build_app, post


@pytest_asyncio.fixture
async def browser() -> E2EEBrowser:
    return await E2EEBrowser.connect()


class TestWhatAFrameIsBoundTo:
    """A frame opens only for the request it was sealed for, as the kind it was sealed as, and once."""

    @pytest.mark.asyncio
    async def test_a_captured_request_cannot_be_replayed(self, browser: E2EEBrowser) -> None:
        envelope = browser.body("POST", CHAT_PATH, PLAIN)

        first = await run_to_completion(
            AsgiExchange(build_app(), "POST", CHAT_PATH, headers=browser.headers(), body_chunks=(envelope,))
        )
        replay = await run_to_completion(
            AsgiExchange(build_app(), "POST", CHAT_PATH, headers=browser.headers(), body_chunks=(envelope,))
        )

        assert first[0] == 200
        assert replay[0] == 400

    @pytest.mark.asyncio
    async def test_a_request_sealed_for_one_path_is_refused_on_another(self, browser: E2EEBrowser) -> None:
        envelope = browser.body("POST", CHAT_PATH, PLAIN)

        status, _, _ = await run_to_completion(
            AsgiExchange(build_app(), "POST", STREAM_PATH, headers=browser.headers(), body_chunks=(envelope,))
        )

        assert status == 400

    @pytest.mark.asyncio
    async def test_a_request_sealed_for_one_method_is_refused_under_another(self, browser: E2EEBrowser) -> None:
        app = build_app()

        @app.put(CHAT_PATH)
        async def _put(request: Request) -> dict[str, object]:
            return await request.json()

        status, _, _ = await run_to_completion(
            AsgiExchange(app, "PUT", CHAT_PATH, headers=browser.headers(), body_chunks=(browser.body("POST", CHAT_PATH, PLAIN),))
        )

        assert status == 400

    @pytest.mark.asyncio
    async def test_a_pair_token_frame_is_not_accepted_as_a_body(self, browser: E2EEBrowser) -> None:
        frame = browser.seal(FrameKind.PAIR, "POST", CHAT_PATH, json.dumps(PLAIN).encode())

        status, _, _ = await run_to_completion(
            AsgiExchange(build_app(), "POST", CHAT_PATH, headers=browser.headers(), body_chunks=(browser.envelope(frame),))
        )

        assert status == 400

    @pytest.mark.asyncio
    async def test_a_frame_of_another_session_is_refused(self, browser: E2EEBrowser) -> None:
        other = await E2EEBrowser.connect()

        status, _, _ = await run_to_completion(
            AsgiExchange(
                build_app(),
                "POST",
                CHAT_PATH,
                headers=browser.headers(),
                body_chunks=(other.body("POST", CHAT_PATH, PLAIN),),
            )
        )

        assert status == 400


class TestPairToken:
    @pytest.mark.asyncio
    async def test_the_pair_token_is_opened_for_the_layers_below(self, browser: E2EEBrowser) -> None:
        exchange = AsgiExchange(
            build_app(),
            "GET",
            CHAT_PATH,
            headers=[
                (E2EE_SESSION_HEADER, browser.session_id),
                (E2EE_PAIR_CIPHERTEXT_HEADER, browser.pair_header("GET", CHAT_PATH, "pair-token-123")),
            ],
        )

        status, _, body = await run_to_completion(exchange)

        assert status == 200
        assert browser.open_json("GET", CHAT_PATH, body) == {"pairToken": "pair-token-123"}

    @pytest.mark.asyncio
    async def test_a_pair_token_in_the_query_string_is_not_read(self, browser: E2EEBrowser) -> None:
        exchange = AsgiExchange(
            build_app(),
            "GET",
            CHAT_PATH,
            headers=[(E2EE_SESSION_HEADER, browser.session_id)],
            query_string=b"e2ee_pair=" + browser.pair_header("GET", CHAT_PATH, "pair-token-123").encode(),
        )

        _, _, body = await run_to_completion(exchange)

        assert browser.open_json("GET", CHAT_PATH, body) == {"pairToken": None}

    @pytest.mark.asyncio
    async def test_a_forged_pair_token_is_refused(self, browser: E2EEBrowser) -> None:
        exchange = AsgiExchange(
            build_app(),
            "GET",
            CHAT_PATH,
            headers=[(E2EE_SESSION_HEADER, browser.session_id), (E2EE_PAIR_CIPHERTEXT_HEADER, "not-a-ciphertext")],
        )

        status, _, _ = await run_to_completion(exchange)

        assert status == 400

    @pytest.mark.asyncio
    async def test_a_pair_token_sealed_for_another_path_is_refused(self, browser: E2EEBrowser) -> None:
        exchange = AsgiExchange(
            build_app(),
            "GET",
            CHAT_PATH,
            headers=[
                (E2EE_SESSION_HEADER, browser.session_id),
                (E2EE_PAIR_CIPHERTEXT_HEADER, browser.pair_header("GET", "/api/v1/chats/other", "pair-token-123")),
            ],
        )

        status, _, _ = await run_to_completion(exchange)

        assert status == 400


class TestSession:
    @pytest.mark.asyncio
    async def test_a_served_request_extends_the_session(self, browser: E2EEBrowser) -> None:
        store = get_e2ee_session_store()
        before = (await store.get(browser.session_id)).expires_at  # type: ignore[union-attr]
        await asyncio.sleep(0.01)

        await post(browser, PLAIN)

        refreshed = await store.get(browser.session_id)
        assert refreshed is not None
        assert refreshed.expires_at > before
