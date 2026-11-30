"""Noise_NK_25519_ChaChaPoly_SHA256 against the official test vector and against the ways a handshake can be attacked.

The vector comes from the Noise reference vectors (cacophony). The browser implements the same pattern with other
libraries and replays the same file (``shared/config/e2ee_noise_vectors.json``), so a passing pair of suites means the
two languages derive the same keys.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from nacl import bindings

from app.remote_access.e2ee.crypto import E2EECryptoError, generate_keypair
from app.remote_access.e2ee.noise import Handshake, HandshakeError, Role, aead_open, aead_seal

_VECTORS = json.loads((Path(__file__).resolve().parents[3] / "shared" / "config" / "e2ee_noise_vectors.json").read_text("utf-8"))
_HANDSHAKE = _VECTORS["handshake"]
_PROLOGUE = b"test-prologue"


def _official_pair() -> tuple[Handshake, Handshake]:
    initiator = Handshake(
        Role.INITIATOR,
        prologue=bytes.fromhex(_HANDSHAKE["prologue"]),
        remote_static=bytes.fromhex(_HANDSHAKE["responder_static_public"]),
        ephemeral_secret=bytes.fromhex(_HANDSHAKE["initiator_ephemeral_secret"]),
    )
    responder = Handshake(
        Role.RESPONDER,
        prologue=bytes.fromhex(_HANDSHAKE["prologue"]),
        static_secret=bytes.fromhex(_HANDSHAKE["responder_static_secret"]),
        ephemeral_secret=bytes.fromhex(_HANDSHAKE["responder_ephemeral_secret"]),
    )
    return initiator, responder


def _pair(prologue: bytes = _PROLOGUE) -> tuple[Handshake, Handshake, bytes]:
    public, secret = generate_keypair()
    initiator = Handshake(Role.INITIATOR, prologue=prologue, remote_static=public)
    responder = Handshake(Role.RESPONDER, prologue=prologue, static_secret=secret)
    return initiator, responder, public


class TestOfficialVector:
    def test_both_handshake_messages_and_the_hash_match(self) -> None:
        initiator, responder = _official_pair()
        messages = _HANDSHAKE["messages"]

        first = initiator.write_message(bytes.fromhex(messages[0]["payload"]))
        assert first.hex() == messages[0]["ciphertext"]
        assert responder.read_message(first) == bytes.fromhex(messages[0]["payload"])

        second = responder.write_message(bytes.fromhex(messages[1]["payload"]))
        assert second.hex() == messages[1]["ciphertext"]
        assert initiator.read_message(second) == bytes.fromhex(messages[1]["payload"])

        assert initiator.handshake_hash.hex() == _HANDSHAKE["handshake_hash"]
        assert responder.handshake_hash.hex() == _HANDSHAKE["handshake_hash"]

    def test_the_transport_messages_match_with_the_keys_split_yields(self) -> None:
        initiator, responder = _official_pair()
        responder.read_message(initiator.write_message(bytes.fromhex(_HANDSHAKE["messages"][0]["payload"])))
        initiator.read_message(responder.write_message(bytes.fromhex(_HANDSHAKE["messages"][1]["payload"])))
        keys = initiator.split()
        assert keys == responder.split()
        assert keys.initiator_to_responder.hex() == _VECTORS["transport"]["key_initiator_to_responder"]
        assert keys.responder_to_initiator.hex() == _VECTORS["transport"]["key_responder_to_initiator"]

        counters = {True: 0, False: 0}
        for index, message in enumerate(_HANDSHAKE["messages"][2:]):
            from_initiator = index % 2 == 0
            key = keys.initiator_to_responder if from_initiator else keys.responder_to_initiator
            counter = counters[from_initiator]
            sealed = aead_seal(key, counter, b"", bytes.fromhex(message["payload"]))
            assert sealed.hex() == message["ciphertext"]
            assert aead_open(key, counter, b"", bytes.fromhex(message["ciphertext"])) == bytes.fromhex(message["payload"])
            counters[from_initiator] += 1


class TestHandshake:
    def test_both_sides_derive_the_same_keys_and_carry_the_payloads(self) -> None:
        initiator, responder, _ = _pair()

        assert responder.read_message(initiator.write_message(b"hello")) == b"hello"
        assert initiator.read_message(responder.write_message(b"session-id")) == b"session-id"

        assert initiator.split() == responder.split()
        assert initiator.handshake_hash == responder.handshake_hash

    def test_every_handshake_has_keys_of_its_own_even_for_the_same_static_key(self) -> None:
        public, secret = generate_keypair()
        keys = []
        for _ in range(2):
            initiator = Handshake(Role.INITIATOR, prologue=_PROLOGUE, remote_static=public)
            responder = Handshake(Role.RESPONDER, prologue=_PROLOGUE, static_secret=secret)
            responder.read_message(initiator.write_message())
            initiator.read_message(responder.write_message())
            keys.append(initiator.split())

        assert keys[0] != keys[1]

    def test_a_responder_that_does_not_hold_the_pinned_key_cannot_answer(self) -> None:
        initiator, _, _ = _pair()
        _, impostor_secret = generate_keypair()
        impostor = Handshake(Role.RESPONDER, prologue=_PROLOGUE, static_secret=impostor_secret)

        with pytest.raises(HandshakeError):
            impostor.read_message(initiator.write_message())

    def test_a_different_prologue_does_not_authenticate(self) -> None:
        public, secret = generate_keypair()
        initiator = Handshake(Role.INITIATOR, prologue=b"myrm-remote-e2ee/2", remote_static=public)
        responder = Handshake(Role.RESPONDER, prologue=b"myrm-remote-e2ee/3", static_secret=secret)

        with pytest.raises(HandshakeError):
            responder.read_message(initiator.write_message(b"payload"))

    @pytest.mark.parametrize("position", [0, 31, 32, 47])
    def test_a_flipped_byte_in_the_first_message_does_not_authenticate(self, position: int) -> None:
        initiator, responder, _ = _pair()
        message = bytearray(initiator.write_message())
        message[position] ^= 0x01

        with pytest.raises(HandshakeError):
            responder.read_message(bytes(message))

    @pytest.mark.parametrize("position", [0, 31, 32, 47])
    def test_a_flipped_byte_in_the_reply_does_not_authenticate(self, position: int) -> None:
        initiator, responder, _ = _pair()
        responder.read_message(initiator.write_message())
        reply = bytearray(responder.write_message(b"id"))
        reply[position % len(reply)] ^= 0x01

        with pytest.raises(HandshakeError):
            initiator.read_message(bytes(reply))

    def test_a_low_order_ephemeral_key_is_refused(self) -> None:
        _, responder, _ = _pair()

        with pytest.raises(HandshakeError):
            responder.read_message(bytes(32) + bytes(16))

    @pytest.mark.parametrize("length", [0, 47, 65536])
    def test_a_message_of_the_wrong_length_is_refused(self, length: int) -> None:
        _, responder, _ = _pair()

        with pytest.raises(HandshakeError):
            responder.read_message(bytes(length))

    def test_a_payload_that_does_not_fit_a_message_is_refused(self) -> None:
        initiator, _, _ = _pair()

        with pytest.raises(HandshakeError):
            initiator.write_message(bytes(65535))

    def test_the_roles_must_take_turns(self) -> None:
        initiator, responder, _ = _pair()

        with pytest.raises(HandshakeError):
            responder.write_message()
        initiator.write_message()
        with pytest.raises(HandshakeError):
            initiator.write_message()
        with pytest.raises(HandshakeError):
            initiator.split()

    def test_a_replayed_first_message_gets_a_reply_with_keys_of_its_own(self) -> None:
        """The responder mixes its own fresh ephemeral key in, and the replayer lacks the initiator's ephemeral secret."""
        public, secret = generate_keypair()
        hello = Handshake(Role.INITIATOR, prologue=_PROLOGUE, remote_static=public).write_message()
        keys = []
        for _ in range(2):
            responder = Handshake(Role.RESPONDER, prologue=_PROLOGUE, static_secret=secret)
            responder.read_message(hello)
            responder.write_message()
            keys.append(responder.split())

        assert keys[0] != keys[1]

    def test_keys_of_wrong_size_are_refused(self) -> None:
        with pytest.raises(HandshakeError):
            Handshake(Role.INITIATOR, prologue=_PROLOGUE, remote_static=bytes(31))
        with pytest.raises(HandshakeError):
            Handshake(Role.RESPONDER, prologue=_PROLOGUE, static_secret=bytes(33))
        with pytest.raises(HandshakeError):
            Handshake(Role.INITIATOR, prologue=_PROLOGUE)


class TestAead:
    def test_a_wrong_counter_ad_or_key_does_not_open(self) -> None:
        key = bytes(range(32))
        sealed = aead_seal(key, 5, b"ad", b"plaintext")

        assert aead_open(key, 5, b"ad", sealed) == b"plaintext"
        for counter, ad, other_key in ((6, b"ad", key), (5, b"AD", key), (5, b"ad", bytes(32))):
            with pytest.raises(E2EECryptoError):
                aead_open(other_key, counter, ad, sealed)

    @pytest.mark.parametrize("counter", [-1, 1 << 53])
    def test_a_counter_a_browser_could_not_represent_is_refused(self, counter: int) -> None:
        with pytest.raises(E2EECryptoError):
            aead_seal(bytes(32), counter, b"", b"x")

    def test_the_largest_counter_a_browser_can_represent_is_accepted(self) -> None:
        key = bytes(range(32))

        assert aead_open(key, (1 << 53) - 1, b"", aead_seal(key, (1 << 53) - 1, b"", b"x")) == b"x"

    def test_the_underlying_primitive_is_the_one_the_vectors_use(self) -> None:
        # The IETF construction takes a 12-byte nonce; the framework's layout is 4 zero bytes then the counter.
        key = bytes(range(32))
        expected = bindings.crypto_aead_chacha20poly1305_ietf_encrypt(b"m", b"a", bytes(4) + (7).to_bytes(8, "little"), key)

        assert aead_seal(key, 7, b"a", b"m") == expected
