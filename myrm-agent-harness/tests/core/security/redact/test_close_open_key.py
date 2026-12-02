"""``close_open_key``: a text that stops inside a private key ends with the key closed, so what is put behind it stays.

Masking takes a header with no end marker for a key that runs to the end of its text. A cut leaves exactly that behind
(the head of a cut text has the header and part of the body), and so does any text with something appended to it (an
exit code, the other stream). The key is closed where the text ends: its body is masked and the end marker of the
header's own kind follows.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.core.security.redact import close_open_key, redact_sensitive_text
from tests.support.fake_secrets import key_body_lines

_REDACTED = "...redacted..."
_KINDS = [
    "PRIVATE KEY",
    "RSA PRIVATE KEY",
    "EC PRIVATE KEY",
    "OPENSSH PRIVATE KEY",
    "ENCRYPTED PRIVATE KEY",
    "PGP PRIVATE KEY BLOCK",
]
_NOTICE = "\n\n[Truncated: 99999 chars -> first 100 + last 100]\n\n"
_TAIL = "last line of the output\n[exit_code: 1]"


def _key(kind: str, lines: int = 30) -> tuple[str, list[str], str]:
    """The header, the body lines and the end marker of a fake key."""
    return f"-----BEGIN {kind}-----", key_body_lines(lines * 64, 64, seed=lines), f"-----END {kind}-----"


def _closed(header: str, footer: str, before: str = "") -> str:
    return f"{before}{header}\n{_REDACTED}\n{footer}"


def _shows_body(shown: str, body: list[str]) -> bool:
    return any(line[:24] in shown for line in body)


class TestAHeadCutThroughAKey:
    @pytest.mark.parametrize("kind", _KINDS)
    def test_the_head_ends_with_the_key_masked_and_closed_by_the_end_marker_of_its_kind(self, kind: str) -> None:
        header, body, footer = _key(kind)
        head = "before\n" + "\n".join([header, *body[:12]])

        assert close_open_key(head) == _closed(header, footer, "before\n")

    @pytest.mark.parametrize("kind", _KINDS)
    def test_the_notice_and_the_tail_stay_through_the_masking_that_follows(self, kind: str) -> None:
        header, body, footer = _key(kind)
        head = "\n".join([header, *body[:12]])

        shown = redact_sensitive_text(close_open_key(head) + _NOTICE + _TAIL)

        assert shown == _closed(header, footer) + _NOTICE + _TAIL

    def test_without_closing_the_masking_takes_the_notice_and_the_tail_with_the_key(self) -> None:
        header, body, _ = _key("RSA PRIVATE KEY")
        head = "\n".join([header, *body[:12]])

        shown = redact_sensitive_text(head + _NOTICE + _TAIL)

        assert shown == f"{header}\n{_REDACTED}"

    def test_a_header_at_the_very_end_of_the_head_is_closed_too(self) -> None:
        header, _, footer = _key("RSA PRIVATE KEY")

        assert close_open_key(f"line\n{header}") == _closed(header, footer, "line\n")

    def test_the_text_before_the_key_and_a_key_closed_before_it_stay(self) -> None:
        first_header, first_body, first_footer = _key("RSA PRIVATE KEY", lines=5)
        header, body, footer = _key("EC PRIVATE KEY")
        whole_first = "\n".join([first_header, *first_body, first_footer])
        head = f"{whole_first}\nbetween\n" + "\n".join([header, *body[:3]])

        assert close_open_key(head) == f"{whole_first}\nbetween\n" + _closed(header, footer)

    def test_a_footer_before_the_header_does_not_close_it(self) -> None:
        header, body, footer = _key("RSA PRIVATE KEY")
        head = "\n".join([footer, header, *body[:3]])

        assert close_open_key(head) == f"{footer}\n" + _closed(header, footer)

    def test_a_header_quoted_in_prose_is_a_key_to_the_masking_and_ends_there(self) -> None:
        header, _, footer = _key("PRIVATE KEY")

        assert close_open_key(f"a PEM file starts with {header} and goes on") == _closed(
            header, footer, "a PEM file starts with "
        )


class TestAKeyOnTheLineOfItsHeader:
    def test_a_json_string_that_holds_the_key_shows_none_of_it(self) -> None:
        header, body, footer = _key("PRIVATE KEY")
        head = f'{{"private_key": "{header}\\n' + "\\n".join(body[:6])

        closed = close_open_key(head)

        assert closed == f'{{"private_key": "{header}\n{_REDACTED}\n{footer}'
        assert not _shows_body(closed, body)

    def test_a_key_with_its_lines_joined_by_spaces_shows_none_of_it(self) -> None:
        header, body, footer = _key("RSA PRIVATE KEY")
        head = f"KEY={header} " + " ".join(body[:6])

        closed = close_open_key(head)

        assert closed == _closed(header, footer, "KEY=")
        assert not _shows_body(closed, body)

    def test_a_body_that_starts_on_the_header_line_is_gone(self) -> None:
        header, body, footer = _key("RSA PRIVATE KEY")
        head = f"stdout: {header}{body[0]}\n{body[1]}\n{body[2][:20]}"

        closed = close_open_key(head)

        assert closed == _closed(header, footer, "stdout: ")
        assert not _shows_body(closed, body)


class TestATextThatIsNoCutThroughAKey:
    @pytest.mark.parametrize("kind", _KINDS)
    def test_a_key_that_ends_before_the_end_of_the_text_is_left_as_it_is(self, kind: str) -> None:
        header, body, footer = _key(kind)
        text = "\n".join([header, *body, footer]) + "\nmore output"

        assert close_open_key(text) == text

    @pytest.mark.parametrize(
        "text",
        [
            "",
            "ordinary output\nwith lines",
            "-----BEGIN CERTIFICATE-----\nMIIBkTCB+wIJAL\n",
            "-----BEGIN PUBLIC KEY-----\nMFwwDQYJKoZIhvcNAQEBBQADSwAwSA\n",
        ],
        ids=["empty", "plain", "open certificate", "open public key"],
    )
    def test_a_text_with_no_open_private_key_comes_back_as_it_is(self, text: str) -> None:
        assert close_open_key(text) == text

    def test_a_certificate_after_a_closed_key_does_not_count_as_a_key(self) -> None:
        header, body, footer = _key("RSA PRIVATE KEY", lines=5)
        text = "\n".join([header, *body, footer]) + "\n-----BEGIN CERTIFICATE-----\nMIIBkTCB"

        assert close_open_key(text) == text

    def test_a_text_full_of_certificates_is_scanned_to_its_start_and_left_alone(self) -> None:
        text = "-----BEGIN CERTIFICATE-----\nMIIBkTCB\n-----END CERTIFICATE-----\n" * 4_000

        assert close_open_key(text) == text


class TestATailThatGoesOnInsideTheKey:
    @pytest.mark.parametrize("kind", _KINDS)
    def test_the_head_is_left_to_the_masking_that_pairs_its_header_with_the_end_marker_in_the_tail(
        self, kind: str
    ) -> None:
        header, body, footer = _key(kind)
        head = "\n".join([header, *body[:12]])
        tail = "\n".join([*body[20:], footer]) + "\n" + _TAIL

        assert close_open_key(head, tail) == head

        shown = redact_sensitive_text(head + _NOTICE + tail)

        assert not _shows_body(shown, body)
        assert shown.endswith(f"{footer}\n{_TAIL}")

    def test_a_tail_with_a_key_of_its_own_does_not_hold_the_head_open(self) -> None:
        header, body, footer = _key("RSA PRIVATE KEY")
        other_header, other_body, other_footer = _key("EC PRIVATE KEY", lines=5)
        head = "\n".join([header, *body[:12]])
        tail = "\n".join([other_header, *other_body, other_footer]) + "\n" + _TAIL

        assert close_open_key(head, tail) == _closed(header, footer)

    def test_a_tail_of_ordinary_text_does_not_hold_the_head_open(self) -> None:
        header, body, footer = _key("RSA PRIVATE KEY")
        head = "\n".join([header, *body[:12]])

        assert close_open_key(head, _TAIL) == _closed(header, footer)

    def test_an_end_marker_within_reach_of_the_tail_start_holds_the_head_open(self) -> None:
        header, body, footer = _key("RSA PRIVATE KEY")
        head = "\n".join([header, *body[:12]])
        tail = "x" * 16_000 + "\n" + footer

        assert close_open_key(head, tail) == head

    def test_an_end_marker_beyond_reach_of_the_tail_start_does_not(self) -> None:
        header, body, footer = _key("RSA PRIVATE KEY")
        head = "\n".join([header, *body[:12]])
        tail = "x" * 17_000 + "\n" + footer

        assert close_open_key(head, tail) == _closed(header, footer)


class TestWhatTheRedactorLeavesOpen:
    def test_a_masked_lone_header_is_closed_and_what_is_put_behind_it_stays(self) -> None:
        header, _, footer = _key("PRIVATE KEY")
        masked = redact_sensitive_text(f"docs: a PEM file starts with {header}\nand then prose")

        assert masked == f"docs: a PEM file starts with {header}\n{_REDACTED}"

        closed = close_open_key(masked)

        assert closed == _closed(header, footer, "docs: a PEM file starts with ")
        assert redact_sensitive_text(closed + "\n[exit_code: 1]") == closed + "\n[exit_code: 1]"

    @pytest.mark.parametrize("kind", _KINDS)
    def test_the_closed_head_is_what_masking_leaves_of_a_whole_key(self, kind: str) -> None:
        header, body, footer = _key(kind)
        closed = close_open_key("\n".join([header, *body[:12]]))

        assert redact_sensitive_text(closed) == closed
        assert redact_sensitive_text("\n".join([header, *body, footer])) == closed

    @pytest.mark.parametrize("kind", _KINDS)
    def test_closing_twice_changes_nothing(self, kind: str) -> None:
        header, body, _ = _key(kind)
        closed = close_open_key("\n".join([header, *body[:12]]))

        assert close_open_key(closed) == closed
