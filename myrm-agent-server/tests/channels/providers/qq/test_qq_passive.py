"""PassiveLedger: window, reply budget and sequence numbers of the inbound messages a QQ bot answers."""

from __future__ import annotations

from app.channels.providers.qq.passive import PassiveLedger, PassiveTicket

_T0 = 1_000.0
_HOUR = 3600.0
_FIVE_MINUTES = 300.0


class _Clock:
    def __init__(self, now: float = _T0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _ledger(*, capacity: int = 256) -> tuple[PassiveLedger, _Clock]:
    clock = _Clock()
    return PassiveLedger(clock=clock, capacity=capacity), clock


def _claim_all(ledger: PassiveLedger, chat_id: str, count: int) -> list[PassiveTicket | None]:
    return [ledger.claim(chat_id) for _ in range(count)]


class TestBudget:
    def test_c2c_allows_four_replies_numbered_from_one(self) -> None:
        ledger, _ = _ledger()
        ledger.record_inbound("u1", "c2c", "m1")

        tickets = _claim_all(ledger, "u1", 5)

        assert [t and (t.msg_id, t.msg_seq) for t in tickets] == [("m1", 1), ("m1", 2), ("m1", 3), ("m1", 4), None]

    def test_group_allows_five_replies(self) -> None:
        ledger, _ = _ledger()
        ledger.record_inbound("g1", "group", "m1")

        tickets = _claim_all(ledger, "g1", 6)

        assert [t.msg_seq if t else None for t in tickets] == [1, 2, 3, 4, 5, None]

    def test_guild_channel_documents_no_count(self) -> None:
        ledger, _ = _ledger()
        ledger.record_inbound("c1", "channel", "m1")

        assert all(ledger.claim("c1") is not None for _ in range(50))

    def test_unknown_chat_type_gets_the_strictest_rule(self) -> None:
        ledger, clock = _ledger()
        ledger.record_inbound("x1", "dm", "m1")

        clock.now = _T0 + _FIVE_MINUTES - 10
        assert ledger.claim("x1") is not None
        clock.now = _T0 + _FIVE_MINUTES
        assert ledger.claim("x1") is None


class TestWindow:
    def test_c2c_window_closes_a_margin_before_one_hour(self) -> None:
        ledger, clock = _ledger()
        ledger.record_inbound("u1", "c2c", "m1")

        clock.now = _T0 + _HOUR - 2.5
        assert ledger.claim("u1") is not None
        clock.now = _T0 + _HOUR - 2.0
        assert ledger.claim("u1") is None

    def test_guild_channel_window_is_five_minutes(self) -> None:
        ledger, clock = _ledger()
        ledger.record_inbound("c1", "channel", "m1")

        clock.now = _T0 + _FIVE_MINUTES - 2.5
        assert ledger.claim("c1") is not None
        clock.now = _T0 + _FIVE_MINUTES - 2.0
        assert ledger.claim("c1") is None

    def test_a_repeated_inbound_event_does_not_extend_window_or_reset_budget(self) -> None:
        ledger, clock = _ledger()
        ledger.record_inbound("u1", "c2c", "m1")
        _claim_all(ledger, "u1", 1)

        clock.now = _T0 + _HOUR - 10
        ledger.record_inbound("u1", "c2c", "m1")

        ticket = ledger.claim("u1")
        assert ticket is not None and ticket.msg_seq == 2
        clock.now = _T0 + _HOUR
        assert ledger.claim("u1") is None  # two of four replies are left: only the window ended it

    def test_an_inbound_event_without_id_books_nothing(self) -> None:
        ledger, _ = _ledger()
        ledger.record_inbound("u1", "c2c", "")

        assert ledger.claim("u1") is None


class TestSelection:
    def test_the_message_being_answered_wins_over_a_newer_one(self) -> None:
        ledger, _ = _ledger()
        ledger.record_inbound("g1", "group", "old")
        ledger.record_inbound("g1", "group", "new")

        answered = ledger.claim("g1", reply_to_id="old")
        unaddressed = ledger.claim("g1")

        assert answered is not None and (answered.msg_id, answered.msg_seq) == ("old", 1)
        assert unaddressed is not None and (unaddressed.msg_id, unaddressed.msg_seq) == ("new", 1)

    def test_an_unknown_reply_target_falls_back_to_the_newest_message(self) -> None:
        ledger, _ = _ledger()
        ledger.record_inbound("g1", "group", "m1")

        ticket = ledger.claim("g1", reply_to_id="never-seen")

        assert ticket is not None and ticket.msg_id == "m1"

    def test_a_used_up_newest_message_leaves_the_older_one_usable(self) -> None:
        ledger, _ = _ledger()
        ledger.record_inbound("g1", "group", "old")
        ledger.record_inbound("g1", "group", "new")
        _claim_all(ledger, "g1", 5)

        ticket = ledger.claim("g1")

        assert ticket is not None and (ticket.msg_id, ticket.msg_seq) == ("old", 1)

    def test_chats_are_booked_apart(self) -> None:
        ledger, _ = _ledger()
        ledger.record_inbound("g1", "group", "m1")
        ledger.record_inbound("g2", "group", "m2")

        ticket = ledger.claim("g1")

        assert ticket is not None and (ticket.chat_id, ticket.msg_id) == ("g1", "m1")
        assert ledger.claim("g3") is None


class TestReserve:
    def test_an_optional_message_leaves_the_last_slots_to_the_answer(self) -> None:
        ledger, _ = _ledger()
        ledger.record_inbound("g1", "group", "m1")
        _claim_all(ledger, "g1", 2)

        typing = ledger.claim("g1", reserve=2)
        refused = ledger.claim("g1", reserve=2)
        answers = _claim_all(ledger, "g1", 3)

        assert typing is not None and typing.msg_seq == 3
        assert refused is None
        assert [t.msg_seq if t else None for t in answers] == [4, 5, None]

    def test_a_fresh_message_has_room_for_the_typing_indicator(self) -> None:
        ledger, _ = _ledger()
        ledger.record_inbound("u1", "c2c", "m1")

        ticket = ledger.claim("u1", reserve=2)

        assert ticket is not None and ticket.msg_seq == 1


class TestRefusals:
    def test_a_spent_message_is_not_booked_again(self) -> None:
        ledger, _ = _ledger()
        ledger.record_inbound("g1", "group", "m1")
        ticket = ledger.claim("g1")
        assert ticket is not None

        ledger.mark_spent(ticket)

        assert ledger.claim("g1") is None
        assert "budget" in ledger.explain("g1")

    def test_renew_takes_the_next_sequence_number_of_the_same_message(self) -> None:
        ledger, _ = _ledger()
        ledger.record_inbound("g1", "group", "m1")
        first = ledger.claim("g1")
        assert first is not None

        renewed = ledger.renew(first)

        assert renewed is not None and (renewed.msg_id, renewed.msg_seq) == ("m1", 2)

    def test_renew_gives_nothing_for_a_spent_expired_or_unknown_message(self) -> None:
        ledger, clock = _ledger()
        ledger.record_inbound("g1", "group", "spent")
        ledger.record_inbound("g2", "group", "expired")
        spent = ledger.claim("g1")
        expired = ledger.claim("g2")
        assert spent is not None and expired is not None
        ledger.mark_spent(spent)
        clock.now = _T0 + _HOUR

        ghost = PassiveTicket("g9", "ghost", 1)

        assert ledger.renew(spent) is None
        assert ledger.renew(expired) is None
        assert ledger.renew(ghost) is None
        ledger.mark_spent(ghost)  # a ticket the ledger no longer holds is ignored


class TestExplain:
    def test_no_inbound_message_is_known(self) -> None:
        ledger, _ = _ledger()

        assert "no inbound message" in ledger.explain("g1")

    def test_budget_used_up(self) -> None:
        ledger, _ = _ledger()
        ledger.record_inbound("g1", "group", "m1")
        _claim_all(ledger, "g1", 5)

        assert "budget" in ledger.explain("g1")

    def test_window_closed(self) -> None:
        ledger, clock = _ledger()
        ledger.record_inbound("u1", "c2c", "m1")
        clock.now = _T0 + _HOUR

        assert "window" in ledger.explain("u1")


class TestCapacity:
    def test_the_oldest_booking_goes_when_the_ledger_is_full(self) -> None:
        ledger, _ = _ledger(capacity=2)
        ledger.record_inbound("g1", "group", "m1")
        ledger.record_inbound("g2", "group", "m2")
        ledger.record_inbound("g3", "group", "m3")

        assert ledger.claim("g1") is None
        assert ledger.claim("g2") is not None
        assert ledger.claim("g3") is not None

    def test_an_expired_booking_goes_before_an_older_live_one(self) -> None:
        ledger, clock = _ledger(capacity=2)
        ledger.record_inbound("g1", "group", "live")  # open for an hour
        ledger.record_inbound("c1", "channel", "short")  # open for five minutes
        clock.now = _T0 + _FIVE_MINUTES

        ledger.record_inbound("g2", "group", "fresh")

        assert ledger.claim("g1") is not None
        assert ledger.claim("c1") is None
        assert ledger.claim("g2") is not None
