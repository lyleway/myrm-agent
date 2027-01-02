"""The outer mobile push payload carries only type, chatId and ciphertext envelope, never sensitive plaintext."""

from __future__ import annotations

import inspect
import json

import pytest

from app.core.web_push.native_push import MobilePushType, build_mobile_push_payload


def test_builder_exposes_only_the_type_chat_and_envelope_inputs() -> None:
    assert set(inspect.signature(build_mobile_push_payload).parameters) == {"push_type", "chat_id", "envelope"}


def test_payload_has_exactly_type_chat_and_ciphertext_envelope() -> None:
    envelope = "Q2lwaGVydGV4dC1mcmFtZQ"

    payload = build_mobile_push_payload(
        push_type=MobilePushType.APPROVAL_REQUEST,
        chat_id="chat-1",
        envelope=envelope,
    )

    assert payload == {"type": "approval_request", "chatId": "chat-1", "envelope": envelope}
    assert set(payload) == {"type", "chatId", "envelope"}
    wire = json.dumps(payload)
    for forbidden in ("title", "body", "prompt", "reason", "preview", "token"):
        assert forbidden not in wire.lower()


def test_outer_payload_keeps_chat_id_null_when_absent() -> None:
    payload = build_mobile_push_payload(push_type="turn_complete", envelope="c2VhbGVk")

    assert payload == {"type": "turn_complete", "chatId": None, "envelope": "c2VhbGVk"}
    assert set(payload) == {"type", "chatId", "envelope"}


def test_string_types_are_normalized_and_bytes_are_base64url_encoded() -> None:
    payload = build_mobile_push_payload(
        push_type=" TURN_FAILED ",
        chat_id="chat:9",
        envelope=b"\xfb\xff\x00",
    )

    assert payload == {"type": "turn_failed", "chatId": "chat:9", "envelope": "-_8A"}


@pytest.mark.parametrize("push_type", ["", "secret_body", "turn_complete_with_prose"])
def test_unknown_push_types_are_refused(push_type: str) -> None:
    with pytest.raises(ValueError, match="unsupported mobile push type"):
        build_mobile_push_payload(push_type=push_type, envelope="c2VhbGVk")


@pytest.mark.parametrize("chat_id", ["", "chat with spaces", "../chat", "chat/other", "c" * 129])
def test_invalid_chat_ids_are_refused(chat_id: str) -> None:
    with pytest.raises(ValueError, match="chat_id"):
        build_mobile_push_payload(push_type="message", chat_id=chat_id, envelope="c2VhbGVk")


@pytest.mark.parametrize(
    "envelope",
    ["", "plaintext message with spaces", "line\nbreak", "x" * 16385],
)
def test_envelopes_must_be_non_empty_base64url_ciphertext(envelope: str) -> None:
    with pytest.raises(ValueError, match="envelope"):
        build_mobile_push_payload(push_type="message", envelope=envelope)


def test_empty_bytes_envelope_is_refused() -> None:
    with pytest.raises(ValueError, match="envelope"):
        build_mobile_push_payload(push_type="message", envelope=b"")
