"""QQChannel replies: passive while the inbound message still allows it, active after, one sequence number per part."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.channels.core.exceptions import ChannelSendError
from app.channels.providers.qq import QQChannel
from app.channels.providers.qq.api import QQSendError
from app.channels.providers.qq.passive import PassiveLedger
from app.channels.providers.qq.reply import ReplySender
from app.channels.types import MediaAttachment, MediaType, OutboundMessage

_HOUR = 3600.0

# Numeric codes of QQ's error table ("发送群聊消息" / "发送单聊消息").
_MESSAGE_ID_EXPIRED = 304103
_MESSAGE_ID_EXPIRED_V2 = 40034005
_PASSIVE_LIMIT_EXCEEDED = 40034128
_DUPLICATE = 40054005
_ACTIVE_RATE_LIMITED = 40034100
_ACTIVE_REFUSED = 40034105

_TWO_CHUNKS = "a" * 1500 + "\n\n" + "b" * 1500
_THREE_CHUNKS = "x" * 5000


class _Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def _channel(clock: _Clock | None = None) -> QQChannel:
    ch = QQChannel(app_id="test_app", client_secret="test_secret")
    ch._api._access_token = "mock_token"
    ch._api._token_expires_at = 9999999999.0
    if clock is not None:
        ch._ledger = PassiveLedger(clock=clock)
        ch._replies = ReplySender(ch._api, ch._ledger)
    return ch


def _group_inbound(ch: QQChannel, msg_id: str, group: str = "G1") -> None:
    ch._parse_event(
        "GROUP_AT_MESSAGE_CREATE",
        {"author": {"member_openid": "member"}, "content": "hi", "id": msg_id, "group_openid": group},
    )


def _c2c_inbound(ch: QQChannel, msg_id: str, user: str = "U1") -> None:
    ch._parse_event("C2C_MESSAGE_CREATE", {"author": {"user_openid": user}, "content": "hi", "id": msg_id})


def _text(content: str, *, chat_id: str = "G1", reply_to_id: str | None = None) -> OutboundMessage:
    return OutboundMessage(channel="qq", recipient_id=chat_id, content=content, user_id="U", reply_to_id=reply_to_id)


def _image_message(chat_id: str = "G1") -> OutboundMessage:
    image = MediaAttachment(media_type=MediaType.IMAGE, url="https://img.qq.com/1.png", filename="1.png")
    return OutboundMessage(channel="qq", recipient_id=chat_id, content="", user_id="U", media=(image,))


def _ok(msg_id: str = "sent") -> httpx.Response:
    return httpx.Response(200, json={"id": msg_id})


def _refused(code: int, status: int = 400) -> httpx.Response:
    return httpx.Response(status, json={"code": code, "message": "refused"})


def _payloads(post: AsyncMock) -> list[dict[str, object]]:
    return [call.kwargs["json"] for call in post.await_args_list]


def _credentials(post: AsyncMock) -> list[tuple[object, object]]:
    """The ``(msg_id, msg_seq)`` of every request; ``(None, None)`` is an active message."""
    return [(payload.get("msg_id"), payload.get("msg_seq")) for payload in _payloads(post)]


@pytest.fixture
def no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    """A retried chunk waits out its backoff; these tests only look at what is sent."""
    monkeypatch.setattr("app.channels.reliability.retry.asyncio.sleep", AsyncMock())


class TestPassiveReplies:
    @pytest.mark.asyncio
    async def test_typing_and_every_part_of_the_answer_take_consecutive_sequence_numbers(self) -> None:
        ch = _channel()
        _group_inbound(ch, "m1")
        post = AsyncMock(return_value=_ok())

        with patch.object(ch._api._http, "post", post):
            await ch.start_typing("G1")
            await ch.send(_text(_TWO_CHUNKS))

        assert [(p["msg_type"], p["msg_id"], p["msg_seq"]) for p in _payloads(post)] == [
            (6, "m1", 1),
            (0, "m1", 2),
            (0, "m1", 3),
        ]

    @pytest.mark.asyncio
    async def test_the_reply_target_selects_the_inbound_message_that_is_answered(self) -> None:
        ch = _channel()
        _group_inbound(ch, "m1")
        _group_inbound(ch, "m2")
        post = AsyncMock(return_value=_ok())

        with patch.object(ch._api._http, "post", post):
            await ch.send(_text("to the first", reply_to_id="m1"))
            await ch.send(_text("to the latest"))

        assert _credentials(post) == [("m1", 1), ("m2", 1)]

    @pytest.mark.asyncio
    async def test_a_spent_budget_sends_an_active_message_instead_of_failing(self) -> None:
        ch = _channel()
        _group_inbound(ch, "m1")
        post = AsyncMock(return_value=_ok())

        with patch.object(ch._api._http, "post", post):
            for index in range(6):
                await ch.send(_text(f"reply {index}"))

        assert _credentials(post) == [("m1", 1), ("m1", 2), ("m1", 3), ("m1", 4), ("m1", 5), (None, None)]

    @pytest.mark.asyncio
    async def test_a_closed_window_sends_an_active_message(self) -> None:
        clock = _Clock()
        ch = _channel(clock)
        _c2c_inbound(ch, "m1")
        post = AsyncMock(return_value=_ok())

        with patch.object(ch._api._http, "post", post):
            await ch.send(_text("in time", chat_id="U1"))
            clock.now += _HOUR
            await ch.send(_text("too late", chat_id="U1"))

        assert _credentials(post) == [("m1", 1), (None, None)]

    @pytest.mark.asyncio
    async def test_a_message_with_no_inbound_to_answer_is_active(self) -> None:
        ch = _channel()
        post = AsyncMock(return_value=_ok())

        with patch.object(ch._api._http, "post", post):
            await ch.send(_text("scheduled", chat_id="G9"))

        assert _credentials(post) == [(None, None)]


class TestPassiveCredentialRefused:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("code", [_MESSAGE_ID_EXPIRED, _MESSAGE_ID_EXPIRED_V2, _PASSIVE_LIMIT_EXCEEDED])
    async def test_qq_refusing_the_credential_falls_back_to_one_active_message(self, code: int) -> None:
        ch = _channel()
        _group_inbound(ch, "m1")
        post = AsyncMock(side_effect=[_refused(code), _ok("active_1"), _ok("active_2")])

        with patch.object(ch._api._http, "post", post):
            first = await ch.send(_text("reply"))
            second = await ch.send(_text("again"))

        assert (first, second) == ("active_1", "active_2")
        # The refused message is not tried again: the second reply goes out active at once.
        assert _credentials(post) == [("m1", 1), (None, None), (None, None)]

    @pytest.mark.asyncio
    async def test_a_budget_spent_in_the_middle_of_an_answer_turns_the_rest_active(self) -> None:
        ch = _channel()
        _group_inbound(ch, "m1")
        post = AsyncMock(side_effect=[_ok("c1"), _refused(_PASSIVE_LIMIT_EXCEEDED), _ok("c2"), _ok("c3")])

        with patch.object(ch._api._http, "post", post):
            result = await ch.send(_text(_THREE_CHUNKS))

        assert result == "c3"
        assert _credentials(post) == [("m1", 1), ("m1", 2), (None, None), (None, None)]

    @pytest.mark.asyncio
    async def test_a_refused_active_message_says_why_it_was_active(self) -> None:
        ch = _channel()
        post = AsyncMock(return_value=_refused(_ACTIVE_REFUSED))

        with patch.object(ch._api._http, "post", post), pytest.raises(QQSendError) as excinfo:
            await ch.send(_text("scheduled", chat_id="G9"))

        assert excinfo.value.retriable is False
        assert str(_ACTIVE_REFUSED) in str(excinfo.value)
        assert "no inbound message" in str(excinfo.value)

    @pytest.mark.asyncio
    async def test_a_refused_fallback_names_the_refused_credential(self) -> None:
        ch = _channel()
        _group_inbound(ch, "m1")
        post = AsyncMock(side_effect=[_refused(_PASSIVE_LIMIT_EXCEEDED), _refused(_ACTIVE_REFUSED)])

        with patch.object(ch._api._http, "post", post), pytest.raises(QQSendError) as excinfo:
            await ch.send(_text("reply"))

        assert str(_PASSIVE_LIMIT_EXCEEDED) in str(excinfo.value)
        assert post.await_count == 2

    @pytest.mark.asyncio
    async def test_the_active_frequency_limit_may_be_retried(self) -> None:
        ch = _channel()
        post = AsyncMock(return_value=_refused(_ACTIVE_RATE_LIMITED))

        with patch.object(ch._api._http, "post", post), pytest.raises(QQSendError) as excinfo:
            await ch.send(_text("scheduled", chat_id="G9"))

        assert (excinfo.value.platform_code, excinfo.value.retriable) == (_ACTIVE_RATE_LIMITED, True)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "answer",
        [
            httpx.Response(502, text="bad gateway"),
            httpx.Response(400, json={"code": str(_PASSIVE_LIMIT_EXCEEDED)}),
            httpx.Response(400, json=[_PASSIVE_LIMIT_EXCEEDED]),
            httpx.Response(400, json={"code": True}),
        ],
    )
    async def test_an_answer_without_a_numeric_code_is_a_plain_rejection(self, answer: httpx.Response) -> None:
        ch = _channel()
        _group_inbound(ch, "m1")
        post = AsyncMock(return_value=answer)

        with patch.object(ch._api._http, "post", post), pytest.raises(ChannelSendError) as excinfo:
            await ch.send(_text("reply"))

        assert isinstance(excinfo.value, QQSendError) and excinfo.value.platform_code == 0
        assert post.await_count == 1


@pytest.mark.usefixtures("no_backoff")
class TestRetriedParts:
    @pytest.mark.asyncio
    async def test_a_retried_chunk_keeps_its_sequence_number(self) -> None:
        ch = _channel()
        _group_inbound(ch, "m1")
        post = AsyncMock(side_effect=[_ok("c1"), httpx.Response(503, text="busy"), _ok("c2")])

        with patch.object(ch._api._http, "post", post):
            result = await ch.send(_text(_TWO_CHUNKS))

        assert result == "c2"
        assert _credentials(post) == [("m1", 1), ("m1", 2), ("m1", 2)]

    @pytest.mark.asyncio
    async def test_a_duplicate_on_a_retry_means_the_chunk_arrived(self) -> None:
        ch = _channel()
        _group_inbound(ch, "m1")
        post = AsyncMock(side_effect=[_ok("c1"), httpx.Response(503, text="busy"), _refused(_DUPLICATE)])

        with patch.object(ch._api._http, "post", post):
            result = await ch.send(_text(_TWO_CHUNKS))

        assert result == "c1"  # QQ no longer shows the id of the chunk that did arrive
        assert _credentials(post) == [("m1", 1), ("m1", 2), ("m1", 2)]

    @pytest.mark.asyncio
    async def test_a_duplicate_on_a_first_attempt_takes_the_next_sequence_number(self) -> None:
        ch = _channel()
        _group_inbound(ch, "m1")
        post = AsyncMock(side_effect=[_refused(_DUPLICATE), _ok("sent")])

        with patch.object(ch._api._http, "post", post):
            result = await ch.send(_text("reply"))

        assert result == "sent"
        assert _credentials(post) == [("m1", 1), ("m1", 2)]

    @pytest.mark.asyncio
    async def test_a_second_duplicate_is_an_error(self) -> None:
        ch = _channel()
        _group_inbound(ch, "m1")
        post = AsyncMock(side_effect=[_refused(_DUPLICATE), _refused(_DUPLICATE)])

        with patch.object(ch._api._http, "post", post), pytest.raises(QQSendError) as excinfo:
            await ch.send(_text("reply"))

        assert excinfo.value.platform_code == _DUPLICATE
        assert post.await_count == 2


class TestMedia:
    @pytest.mark.asyncio
    async def test_a_media_message_is_a_passive_reply_sent_after_its_upload(self) -> None:
        ch = _channel()
        _group_inbound(ch, "m1")
        post = AsyncMock(side_effect=[httpx.Response(200, json={"file_info": "fi"}), _ok("media_1")])

        with patch.object(ch._api._http, "post", post):
            result = await ch.send(_image_message())

        assert result == "media_1"
        upload, message = _payloads(post)
        assert "msg_id" not in upload and upload["file_type"] == 1
        assert (message["msg_type"], message["msg_id"], message["msg_seq"]) == (7, "m1", 1)

    @pytest.mark.asyncio
    async def test_a_refused_upload_does_not_spend_a_reply(self) -> None:
        ch = _channel()
        _group_inbound(ch, "m1")
        post = AsyncMock(return_value=httpx.Response(400, json={"code": 400}))

        with patch.object(ch._api._http, "post", post), pytest.raises(ChannelSendError):
            await ch.send(_image_message())

        ticket = ch._ledger.claim("G1")
        assert ticket is not None and ticket.msg_seq == 1

    @pytest.mark.asyncio
    async def test_a_refused_credential_resends_the_uploaded_media_as_an_active_message(self) -> None:
        ch = _channel()
        _group_inbound(ch, "m1")
        post = AsyncMock(
            side_effect=[httpx.Response(200, json={"file_info": "fi"}), _refused(_PASSIVE_LIMIT_EXCEEDED), _ok("media_1")]
        )

        with patch.object(ch._api._http, "post", post):
            result = await ch.send(_image_message())

        assert result == "media_1"
        assert _credentials(post)[1:] == [("m1", 1), (None, None)]
        assert _payloads(post)[2]["media"] == {"file_info": "fi"}  # uploaded once, not again


class TestTyping:
    @pytest.mark.asyncio
    async def test_typing_is_skipped_when_it_would_take_a_slot_the_answer_needs(self) -> None:
        ch = _channel()
        _group_inbound(ch, "m1")
        for _ in range(3):
            ch._ledger.claim("G1")
        post = AsyncMock(return_value=_ok())

        with patch.object(ch._api._http, "post", post):
            await ch.start_typing("G1")

        post.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_typing_leaves_a_c2c_answer_of_two_chunks_its_slots(self) -> None:
        ch = _channel()
        _c2c_inbound(ch, "m1")
        post = AsyncMock(return_value=_ok())

        with patch.object(ch._api._http, "post", post):
            await ch.start_typing("U1")
            await ch.send(_text(_TWO_CHUNKS, chat_id="U1"))

        assert _credentials(post) == [("m1", 1), ("m1", 2), ("m1", 3)]
