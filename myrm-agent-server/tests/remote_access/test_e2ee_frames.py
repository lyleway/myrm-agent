"""Transport frames: counters, the replay window, and what a frame is bound to.

The shared vectors (``shared/config/e2ee_noise_vectors.json``) pin the wire format byte for byte; the browser
opens the same frames, so a change that breaks either side fails a test on that side.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from app.remote_access.e2ee.crypto import E2EECryptoError
from app.remote_access.e2ee.frames import (
    REPLAY_WINDOW_SIZE,
    FrameContext,
    FrameKind,
    FrameReceiver,
    FrameSender,
    ReplayWindow,
)
from app.remote_access.e2ee.noise import COUNTER_LIMIT, aead_seal

_TRANSPORT = json.loads(
    (Path(__file__).resolve().parents[3] / "shared" / "config" / "e2ee_noise_vectors.json").read_text("utf-8")
)["transport"]
_KEY = bytes(range(32))
_CONTEXT = FrameContext(method="POST", path="/api/v1/chats/c1")
_SMALL_WINDOW = 64


def _ad(kind: FrameKind = FrameKind.BODY, context: FrameContext = _CONTEXT) -> bytes:
    return context.associated_data(kind)


def _vector_key(vector: dict[str, object]) -> bytes:
    return bytes.fromhex(_TRANSPORT[f"key_{vector['direction']}"])


class TestSharedVectors:
    @pytest.mark.parametrize("vector", _TRANSPORT["frames"], ids=lambda v: f"{v['kind']}-{v['counter']}")
    def test_a_frame_of_the_vector_opens_to_its_plaintext(self, vector: dict[str, object]) -> None:
        key = _vector_key(vector)
        context = FrameContext(method=str(vector["method"]), path=str(vector["path"]))

        plaintext = FrameReceiver(key).open(bytes.fromhex(str(vector["frame"])), _ad(FrameKind(str(vector["kind"])), context))

        assert plaintext.decode("utf-8") == vector["plaintext"]

    @pytest.mark.parametrize("vector", _TRANSPORT["frames"], ids=lambda v: f"{v['kind']}-{v['counter']}")
    def test_the_implementation_seals_the_frame_of_the_vector_byte_for_byte(self, vector: dict[str, object]) -> None:
        key = _vector_key(vector)
        context = FrameContext(method=str(vector["method"]), path=str(vector["path"]))
        counter = int(str(vector["counter"]))

        sealed = counter.to_bytes(8, "little") + aead_seal(
            key, counter, _ad(FrameKind(str(vector["kind"])), context), str(vector["plaintext"]).encode("utf-8")
        )

        assert sealed.hex() == vector["frame"]


class TestSenderAndReceiver:
    def test_frames_carry_consecutive_counters_and_open_in_any_order(self) -> None:
        sender, receiver = FrameSender(_KEY), FrameReceiver(_KEY)
        frames = [sender.seal(f"m{i}".encode(), _ad()) for i in range(5)]

        assert [int.from_bytes(frame[:8], "little") for frame in frames] == [0, 1, 2, 3, 4]
        assert [receiver.open(frames[i], _ad()) for i in (3, 0, 4, 1, 2)] == [b"m3", b"m0", b"m4", b"m1", b"m2"]

    def test_a_frame_opens_once(self) -> None:
        sender, receiver = FrameSender(_KEY), FrameReceiver(_KEY)
        frame = sender.seal(b"x", _ad())

        receiver.open(frame, _ad())
        with pytest.raises(E2EECryptoError):
            receiver.open(frame, _ad())

    def test_a_frame_older_than_the_window_is_refused(self) -> None:
        sender, receiver = FrameSender(_KEY), FrameReceiver(_KEY, window_size=_SMALL_WINDOW)
        old = sender.seal(b"old", _ad())
        for _ in range(_SMALL_WINDOW):
            sender.seal(b"skipped", _ad())
        newest = sender.seal(b"new", _ad())

        assert receiver.open(newest, _ad()) == b"new"
        with pytest.raises(E2EECryptoError):
            receiver.open(old, _ad())

    def test_the_oldest_frame_inside_the_window_still_opens(self) -> None:
        sender, receiver = FrameSender(_KEY), FrameReceiver(_KEY, window_size=_SMALL_WINDOW)
        oldest = sender.seal(b"oldest", _ad())
        for _ in range(_SMALL_WINDOW - 2):
            sender.seal(b"skipped", _ad())
        newest = sender.seal(b"new", _ad())

        receiver.open(newest, _ad())

        assert receiver.open(oldest, _ad()) == b"oldest"

    def test_a_slow_response_survives_a_busy_event_stream(self) -> None:
        # A snapshot sealed first and still downloading while an event stream delivers tens of thousands of frames.
        sender, receiver = FrameSender(_KEY), FrameReceiver(_KEY)
        slow = sender.seal(b"slow", _ad())
        for _ in range(20_000):
            sender.seal(b"event", _ad())
        receiver.open(sender.seal(b"newest", _ad()), _ad())

        assert receiver.open(slow, _ad()) == b"slow"
        assert REPLAY_WINDOW_SIZE > 20_000

    def test_a_forged_frame_does_not_move_the_window(self) -> None:
        sender, receiver = FrameSender(_KEY), FrameReceiver(_KEY)
        first = sender.seal(b"first", _ad())
        forged = (COUNTER_LIMIT - 1).to_bytes(8, "little") + bytes(32)

        with pytest.raises(E2EECryptoError):
            receiver.open(forged, _ad())

        assert receiver.open(first, _ad()) == b"first"

    def test_a_failed_authentication_does_not_burn_the_counter(self) -> None:
        sender, receiver = FrameSender(_KEY), FrameReceiver(_KEY)
        frame = sender.seal(b"x", _ad())

        with pytest.raises(E2EECryptoError):
            receiver.open(frame, _ad(FrameKind.JSON))

        assert receiver.open(frame, _ad()) == b"x"

    def test_every_flipped_byte_of_a_frame_is_refused(self) -> None:
        sender, receiver = FrameSender(_KEY), FrameReceiver(_KEY)
        frame = sender.seal(b"payload", _ad())

        for index in range(len(frame)):
            tampered = bytearray(frame)
            tampered[index] ^= 0x01
            with pytest.raises(E2EECryptoError):
                receiver.open(bytes(tampered), _ad())

        assert receiver.open(frame, _ad()) == b"payload"

    def test_a_frame_that_cannot_hold_a_tag_is_refused(self) -> None:
        with pytest.raises(E2EECryptoError):
            FrameReceiver(_KEY).open(bytes(23), _ad())

    def test_a_counter_beyond_what_a_browser_can_represent_is_refused(self) -> None:
        receiver = FrameReceiver(_KEY)
        frame = COUNTER_LIMIT.to_bytes(8, "little") + bytes(32)

        with pytest.raises(E2EECryptoError):
            receiver.open(frame, _ad())

    def test_a_sender_that_ran_out_of_counters_stops(self) -> None:
        sender = FrameSender(_KEY)
        sender._next = COUNTER_LIMIT  # noqa: SLF001 - reaching 2**53 frames is not a test to run

        with pytest.raises(E2EECryptoError, match="exhausted"):
            sender.seal(b"x", _ad())

    def test_the_other_direction_key_does_not_open_the_frame(self) -> None:
        frame = FrameSender(_KEY).seal(b"x", _ad())

        with pytest.raises(E2EECryptoError):
            FrameReceiver(bytes(32)).open(frame, _ad())


class TestWhatAFrameIsBoundTo:
    @pytest.mark.parametrize(
        ("opened_as", "context"),
        [
            (FrameKind.JSON, _CONTEXT),
            (FrameKind.PAIR, _CONTEXT),
            (FrameKind.EVENT, _CONTEXT),
            (FrameKind.BODY, FrameContext(method="PUT", path="/api/v1/chats/c1")),
            (FrameKind.BODY, FrameContext(method="POST", path="/api/v1/chats/c2")),
            (FrameKind.BODY, FrameContext(method="POST", path="/api/v1/chats/c1/")),
        ],
    )
    def test_a_frame_opens_only_as_the_kind_and_for_the_request_it_was_sealed_for(
        self, opened_as: FrameKind, context: FrameContext
    ) -> None:
        frame = FrameSender(_KEY).seal(b"x", _ad())

        with pytest.raises(E2EECryptoError):
            FrameReceiver(_KEY).open(frame, _ad(opened_as, context))

    def test_the_method_is_compared_without_regard_to_case(self) -> None:
        frame = FrameSender(_KEY).seal(b"x", _ad(context=FrameContext(method="patch", path="/p")))

        assert FrameReceiver(_KEY).open(frame, _ad(context=FrameContext(method="PATCH", path="/p"))) == b"x"

    def test_the_path_is_compared_as_the_router_sees_it(self) -> None:
        context = FrameContext(method="GET", path="/api/v1/chats/你好")
        frame = FrameSender(_KEY).seal(b"x", _ad(context=context))

        assert FrameReceiver(_KEY).open(frame, _ad(context=context)) == b"x"


class TestReplayWindowAgainstAModel:
    """The bit-set implementation must agree with the obvious definition on every sequence, shifts past the window included."""

    @pytest.mark.parametrize("seed", range(20))
    def test_random_sequences(self, seed: int) -> None:
        size = 16
        rng = random.Random(seed)
        window = ReplayWindow(size)
        seen: set[int] = set()
        top = -1
        for _ in range(400):
            counter = max(0, (top if top >= 0 else 0) + rng.choice([-40, -17, -16, -15, -3, -1, 0, 1, 2, 5, 16, 17, 90]))
            expected = counter > top or (top - counter < size and counter not in seen)

            assert window.accepts(counter) is expected
            if expected and rng.random() < 0.85:
                window.commit(counter)
                seen.add(counter)
                top = max(top, counter)

    def test_a_counter_outside_the_representable_range_is_never_accepted(self) -> None:
        window = ReplayWindow()

        assert not window.accepts(-1)
        assert not window.accepts(COUNTER_LIMIT)
        assert window.accepts(COUNTER_LIMIT - 1)
