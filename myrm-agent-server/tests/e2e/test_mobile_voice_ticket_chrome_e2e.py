"""Chrome E2E: a paired phone's dictation opens its voice socket with a one-minute ticket and never with its pair token.

Real business flow through the WebUI and the sealed channel, the way a phone does it. The desktop issues the control link of
one chat; the phone page opens it (the desktop key and the pair token ride in the link's fragment, which no server or tunnel
reads); the user holds the mic of the quick-command bar. The one stand-in is the microphone (see
``tests.support.voice_input_chrome``): the E2EE session, the sealed ``POST /pairing-token/ws-ticket`` and the voice socket the
page opens are the product's.

* The first test reads what the page puts on the wire, which is the same whatever the desktop's voice settings are, so it
  writes nothing global.
* The second takes the ticket that page minted and presents it the way a tunnel delivers a phone: the tunnel's host name and
  origin plus the headers its edge adds, through the frontend to the backend. A page on loopback is admitted without any ticket,
  so only this handshake shows whether the ticket opens the socket on a remote address. A dictation of real speech over it must
  come back as its words, and nothing but a ticket may open it.
* The third opens the link without its desktop key. With nothing to seal the pair token in, the page must send it nowhere: no
  header, no address, no ticket, rather than falling back to a plain request that carries it.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_mobile_voice_ticket_chrome_e2e.py::<test_name>
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus
from websockets.typing import Origin

from app.remote_access.e2ee import E2EE_CONTENT_TYPE, E2EE_PAIR_CIPHERTEXT_HEADER, E2EE_SESSION_HEADER, b64url_decode
from app.remote_access.pairing import MOBILE_HUB_CONTROL_PURPOSE, MOBILE_WS_PURPOSE
from tests.support.chrome_mcp_e2e import (
    get_e2e_api_url,
    get_e2e_ui_url,
    http_json,
    open_mcp_page,
    prepare_e2e_ui_session,
    wait_for_state,
    warm_ui_route,
)
from tests.support.sealed_phone import TUNNEL_HOST, TUNNEL_ORIGIN, VOICE_SOCKET
from tests.support.spoken_audio import SPOKEN_WORDS, synthesize_speech, whisper_base_model_cached
from tests.support.voice_input_chrome import install_speaking_microphone, tone_wav

_PAGE_TIMEOUT_MS = 120_000
# Whisper loads on first use and the host may be loaded: the dictation gets this long.
_DICTATION_TIMEOUT_SEC = 300.0
# 250 ms of 16 kHz 16-bit mono audio: the cadence of the browser recorder's chunks.
_AUDIO_CHUNK_BYTES = 8000
# What a tunnel's edge adds to every request it forwards; the server tells a remote caller from a local one by these and the host name.
_EDGE_HEADERS = {"cf-connecting-ip": "203.0.113.9", "cf-ray": "8c0ffee0aa11-AMS", "x-forwarded-proto": "https"}
# Speech-to-text switched on with the key-less Local Whisper, as the voice settings page saves it.
_VOICE_SETTINGS = {"sttEnabled": True, "sttProvider": "local", "sttLocalModel": "base"}
# Local Whisper has no live stream: the server tells the page it transcribes the whole recording at its end.
_BATCH_NOTICE = {"type": "info", "message": "streaming_unavailable", "fallback": "batch"}
_CLEAN_CLOSE = 1000

# The quick-command bar's mic is hold-to-talk; its aria-label names the state (English and Chinese catalogs).
_HOLD_TO_TALK_BUTTON = (
    "Array.from(document.querySelectorAll('button')).find("
    "(b) => /^(Hold to talk|Release to stop|按住说话|松开停止)/.test((b.getAttribute('aria-label') || '').trim()))"
)

# Placeholders, not an f-string: the scripts are mostly braces.
_BAR_READY_JS = "(() => ({ ready: Boolean(__BUTTON__) }))()".replace("__BUTTON__", _HOLD_TO_TALK_BUTTON)

_HOLD_MIC_JS = """(() => {
  const mic = __BUTTON__;
  if (!mic) return { ok: false, err: 'hold-to-talk-button-missing' };
  mic.dispatchEvent(new PointerEvent('pointerdown', {
    bubbles: true, cancelable: true, pointerId: 1, pointerType: 'touch', isPrimary: true,
  }));
  return { ok: true };
})()""".replace("__BUTTON__", _HOLD_TO_TALK_BUTTON)

# What the page sends to trade its token for a ticket, as it hands the request to the network, and how the desktop answers.
_SPY_TICKET_TRADE_JS = """(() => {
  const nativeFetch = window.fetch;
  window.__ticketTrades = [];
  window.fetch = async (input, init) => {
    const url = String(input instanceof Request ? input.url : input);
    const response = await nativeFetch.call(window, input, init);
    if (url.includes('/pairing-token/ws-ticket')) {
      window.__ticketTrades.push({
        url,
        method: String((init && init.method) || 'GET'),
        headers: Array.from(new Headers(init && init.headers).entries()),
        status: response.status,
        answerType: response.headers.get('content-type') || '',
      });
    }
    return response;
  };
  return { ok: true };
})()"""

# Ready once the press has traded its token and opened its socket; how the desktop ends that socket depends on its voice settings.
_TRADE_AND_SOCKET_JS = """(() => {
  const sockets = window.__voiceSockets || [];
  const trades = window.__ticketTrades || [];
  return {
    ready: trades.length > 0 && sockets.length > 0,
    sockets,
    trades,
    bodyLength: (document.body?.innerText || '').length,
  };
})()"""


def _claims(token: str) -> dict[str, object]:
    """The claims a pairing token carries: its first segment, which is all a page can read of it too."""
    claims = json.loads(b64url_decode(token.split(".")[0]))
    assert isinstance(claims, dict), claims
    return claims


def _issued_link(api_url: str) -> tuple[str, str, str]:
    """A chat, the control token the desktop issues for it, and the link a phone opens: the page with its fragment."""
    seeded = http_json("POST", f"{api_url}/api/v1/chats/test/seed-prior-chat-fixture")
    assert isinstance(seeded, dict), seeded
    chat_id = str(seeded.get("prior_chat_id") or "")
    assert chat_id, seeded

    issued = http_json(
        "POST", f"{api_url}/api/v1/remote-access/pairing-token", {"purpose": MOBILE_HUB_CONTROL_PURPOSE, "chat_id": chat_id}
    )
    data = issued.get("data") if isinstance(issued, dict) else None
    assert isinstance(data, dict), issued
    token, mobile_path = str(data.get("token") or ""), str(data.get("mobilePath") or "")
    assert token and mobile_path.startswith(f"/mobile/status/{chat_id}#"), data
    return chat_id, token, mobile_path


def _hold_the_mic_on_the_phone_page(chat_id: str, link: str, microphone: bytes) -> dict[str, object]:
    """Open the phone's page, hold its mic, and return what the press put on the wire once it traded its token and opened its socket."""
    warm_ui_route(f"/mobile/status/{chat_id}")
    with open_mcp_page(link, timeout_ms=_PAGE_TIMEOUT_MS) as (client, page):
        wait_for_state(client, page, _BAR_READY_JS, timeout_sec=90.0, page_url=link)
        install_speaking_microphone(client, page, microphone)
        spied = client.evaluate(page, _SPY_TICKET_TRADE_JS, timeout_sec=15.0)
        assert isinstance(spied, dict) and spied.get("ok") is True, spied

        held = client.evaluate(page, _HOLD_MIC_JS, timeout_sec=15.0)
        assert isinstance(held, dict) and held.get("ok") is True, held
        return wait_for_state(client, page, _TRADE_AND_SOCKET_JS, timeout_sec=90.0)


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_paired_phones_dictation_opens_its_socket_with_a_voice_ticket_and_never_its_pair_token() -> None:
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    chat_id, control_token, mobile_path = _issued_link(api_url)
    answered = _hold_the_mic_on_the_phone_page(chat_id, f"{get_e2e_ui_url().rstrip('/')}{mobile_path}", tone_wav())

    trades, sockets = answered["trades"], answered["sockets"]
    assert isinstance(trades, list) and len(trades) == 1, f"the press trades the control token for one ticket: {answered}"
    trade = trades[0]
    headers = dict(trade["headers"])
    assert trade["method"] == "POST" and trade["status"] == 200, f"the desktop must accept the trade: {trade}"
    assert str(trade["answerType"]).startswith(E2EE_CONTENT_TYPE), f"the ticket must come back sealed: {trade}"
    assert E2EE_SESSION_HEADER.lower() in headers and E2EE_PAIR_CIPHERTEXT_HEADER.lower() in headers, (
        f"the trade must ride the E2EE session with the token sealed beside it: {trade}"
    )
    assert "x-pair-token" not in headers, f"no plain pair token header may leave the page: {trade}"
    assert control_token not in trade["url"] + " ".join(map(str, headers.values())), (
        f"the control token must not appear in the address or in any header in the clear: {trade}"
    )

    assert isinstance(sockets, list) and sockets, f"the press opens a dictation socket: {answered}"
    for socket in sockets:
        query = parse_qs(urlsplit(socket["url"]).query)
        assert query.get("ticket"), f"the voice socket must be opened with the ticket: {socket['url']}"
        assert "pair" not in query and control_token not in socket["url"], (
            f"the pair token must never be part of the socket's address: {socket['url']}"
        )
        claims = _claims(query["ticket"][0])
        assert (claims.get("purpose"), claims.get("chat_id")) == (MOBILE_WS_PURPOSE, chat_id), (
            f"the ticket must be a voice ticket of the chat the phone controls: {claims}"
        )
        issued_at, expires_at = claims.get("iat"), claims.get("exp")
        assert isinstance(issued_at, int) and isinstance(expires_at, int) and 0 < expires_at - issued_at <= 60, (
            f"the ticket must live one minute at most: {claims}"
        )


def _tunnel_socket(ui_url: str, ticket: str | None) -> connect:
    """The voice socket as a phone's browser opens it through a tunnel: the tunnel's host name and origin, its edge headers, one frontend hop."""
    frontend = urlsplit(ui_url)
    query = f"?ticket={ticket}" if ticket else ""
    return connect(
        f"ws://{TUNNEL_HOST['Host']}{VOICE_SOCKET}{query}",
        host=frontend.hostname,
        port=frontend.port,
        origin=Origin(TUNNEL_ORIGIN),
        additional_headers=_EDGE_HEADERS,
        proxy=None,
        open_timeout=30,
    )


async def _dictate(ui_url: str, ticket: str, speech: bytes) -> tuple[list[dict[str, object]], int | None]:
    """Say ``speech`` through the tunnel with ``ticket``: every event the server sent, and the code it closed the socket with."""
    async with asyncio.timeout(_DICTATION_TIMEOUT_SEC), _tunnel_socket(ui_url, ticket) as socket:
        await socket.send(json.dumps({"keyterms": []}))
        for start in range(0, len(speech), _AUDIO_CHUNK_BYTES):
            await socket.send(speech[start : start + _AUDIO_CHUNK_BYTES])
        await socket.send(json.dumps({"action": "close"}))
        events = [json.loads(frame) async for frame in socket]
    return events, socket.close_code


async def _refusal(ui_url: str, ticket: str | None) -> int:
    """The HTTP status the tunnel's handshake is refused with."""
    with pytest.raises(InvalidStatus) as refused:
        async with _tunnel_socket(ui_url, ticket):
            pass
    return refused.value.response.status_code


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="GLOBAL_WRITE",
    workload="STANDARD",
    private_reason="global_write_non_namespace",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_paired_phone_dictates_through_a_tunnel_with_the_ticket_its_page_minted(tmp_path: Path) -> None:
    speech = synthesize_speech(tmp_path / "speech.wav")
    if speech is None:
        pytest.skip("no system speech synthesizer (`say`) to produce real speech")
    if not whisper_base_model_cached():
        pytest.skip("the faster-whisper `base` model is not cached; the test does not download it")

    api_url, ui_url = get_e2e_api_url(), get_e2e_ui_url().rstrip("/")
    prepare_e2e_ui_session(api_url)
    http_json("POST", f"{api_url}/api/v1/features/voice_interaction/toggle", {"enabled": True})
    http_json("PUT", f"{api_url}/api/v1/config/voice", {"deviceId": "web", "value": _VOICE_SETTINGS})
    chat_id, control_token, mobile_path = _issued_link(api_url)

    answered = _hold_the_mic_on_the_phone_page(chat_id, f"{ui_url}{mobile_path}", tone_wav())
    sockets = answered["sockets"]
    assert isinstance(sockets, list) and sockets, f"the press opens a dictation socket: {answered}"
    ticket = parse_qs(urlsplit(sockets[0]["url"]).query)["ticket"][0]

    events, close_code = asyncio.run(_dictate(ui_url, ticket, speech))
    assert events and events[0] == _BATCH_NOTICE, (
        f"the tunnel's socket must reach the dictation endpoint of a voice-ready desktop: {events}"
    )
    final = [event for event in events if event.get("type") == "transcript" and event.get("is_final") is True]
    assert len(final) == 1, f"one dictation ends in one final transcript: {events}"
    assert all(word in str(final[0]["text"]).lower() for word in SPOKEN_WORDS), (
        f"the spoken words must come back over the tunnel's socket: {events}"
    )
    assert close_code == _CLEAN_CLOSE, f"the server must end the dictation with a clean close: {close_code}"

    assert asyncio.run(_refusal(ui_url, None)) == 403, "a handshake with no ticket must be refused on a remote address"
    assert asyncio.run(_refusal(ui_url, control_token)) == 403, "the control token in the ticket slot must not open the socket"


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_phone_whose_link_has_no_desktop_key_sends_its_pair_token_nowhere() -> None:
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    chat_id, control_token, mobile_path = _issued_link(api_url)
    keyless_link = f"{get_e2e_ui_url().rstrip('/')}{mobile_path.split('#')[0]}#pair={control_token}"

    answered = _hold_the_mic_on_the_phone_page(chat_id, keyless_link, tone_wav())

    trades, sockets = answered["trades"], answered["sockets"]
    assert isinstance(trades, list) and len(trades) == 1, f"the press still tries to trade its token for a ticket: {answered}"
    trade = trades[0]
    headers = dict(trade["headers"])
    assert trade["status"] in (401, 403), f"the desktop must refuse a trade that carries no sealed token: {trade}"
    assert not {"x-pair-token", E2EE_SESSION_HEADER.lower(), E2EE_PAIR_CIPHERTEXT_HEADER.lower()} & headers.keys(), (
        f"with no desktop key the page must send neither a plain token nor a half-sealed one: {trade}"
    )
    assert control_token not in json.dumps(trade), f"the pair token must not appear anywhere in the trade: {trade}"

    assert isinstance(sockets, list) and sockets, f"the press still opens a dictation socket: {answered}"
    for socket in sockets:
        query = parse_qs(urlsplit(socket["url"]).query)
        assert not {"ticket", "pair"} & query.keys(), f"the socket must carry no ticket and no pair parameter: {socket['url']}"
        assert control_token not in socket["url"], f"the pair token must not be part of the socket's address: {socket['url']}"
