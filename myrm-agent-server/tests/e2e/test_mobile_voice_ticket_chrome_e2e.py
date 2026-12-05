"""Chrome E2E: a paired phone's dictation opens its voice socket with a one-minute ticket and never with its pair token.

Real business flow through the WebUI and the sealed channel, the way a phone does it. The desktop issues the control link of
one chat; the phone page opens it (the desktop key and the pair token ride in the link's fragment, which no server or tunnel
reads); the user holds the mic of the quick-command bar. The one stand-in is the microphone (see
``tests.support.voice_input_chrome``): the E2EE session, the sealed ``POST /pairing-token/ws-ticket`` and the voice socket the
page opens are the product's. The test reads what the page puts on the wire, which is the same whatever the desktop's voice
settings are, so it writes nothing global. Whether a handshake presenting the ticket is admitted on a remote address is the
middleware's contract (``tests/remote_access/test_voice_ticket.py``): a page on loopback is admitted without it.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_mobile_voice_ticket_chrome_e2e.py
"""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

import pytest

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
from tests.support.voice_input_chrome import install_speaking_microphone, tone_wav

_PAGE_TIMEOUT_MS = 120_000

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


@pytest.mark.chrome_e2e(execution_mode="SHARED", access_scope="NAMESPACE_WRITE", workload="STANDARD")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_paired_phones_dictation_opens_its_socket_with_a_voice_ticket_and_never_its_pair_token() -> None:
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)
    chat_id, control_token, mobile_path = _issued_link(api_url)
    link = f"{get_e2e_ui_url().rstrip('/')}{mobile_path}"

    warm_ui_route(f"/mobile/status/{chat_id}")
    with open_mcp_page(link, timeout_ms=_PAGE_TIMEOUT_MS) as (client, page):
        wait_for_state(client, page, _BAR_READY_JS, timeout_sec=90.0, page_url=link)
        install_speaking_microphone(client, page, tone_wav())
        spied = client.evaluate(page, _SPY_TICKET_TRADE_JS, timeout_sec=15.0)
        assert isinstance(spied, dict) and spied.get("ok") is True, spied

        held = client.evaluate(page, _HOLD_MIC_JS, timeout_sec=15.0)
        assert isinstance(held, dict) and held.get("ok") is True, held
        answered = wait_for_state(client, page, _TRADE_AND_SOCKET_JS, timeout_sec=90.0)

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
