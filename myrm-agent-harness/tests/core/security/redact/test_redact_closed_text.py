"""``redact_closed_text``: a piece that other text follows ends the private key it stops inside.

``redact_sensitive_text`` masks a header with no end marker from the header to the end of the text, which is right for a
text that is masked whole and wrong for a piece that something is put behind afterwards (a hint, a diagnostic, a stack
trace): the next pass takes that with the key. The piece closes the key itself, so what follows stays.
"""

from __future__ import annotations

from typing import cast

import pytest

from myrm_agent_harness.core.security.redact import (
    redact_closed_text,
    redact_for_llm,
    redact_sensitive_text,
    set_redact_enabled,
)
from tests.support.fake_secrets import key_body_lines

_REDACTED = "...redacted..."
_HEADER = "-----BEGIN RSA PRIVATE KEY-----"
_FOOTER = "-----END RSA PRIVATE KEY-----"
_BODY = key_body_lines(12 * 64, 64, seed=7)
_OPEN_KEY = "\n".join([_HEADER, *_BODY[:6]])
_COMPLETE_KEY = "\n".join([_HEADER, *_BODY, _FOOTER])
_BEHIND = "\n\nHint: retry with a smaller file\nDiagnostic Info:\n - exit_code: 3"


def _shows_body(shown: str) -> bool:
    return any(line[:24] in shown for line in _BODY)


class TestAPieceThatStopsInsideAKey:
    def test_the_key_is_masked_and_closed_where_the_piece_ends(self) -> None:
        assert redact_closed_text(f"Error: {_OPEN_KEY}") == f"Error: {_HEADER}\n{_REDACTED}\n{_FOOTER}"

    def test_what_is_put_behind_the_piece_stays_through_the_next_pass(self) -> None:
        shown = redact_sensitive_text(redact_closed_text(f"Error: {_OPEN_KEY}") + _BEHIND)

        assert shown == f"Error: {_HEADER}\n{_REDACTED}\n{_FOOTER}{_BEHIND}"

    def test_plain_masking_takes_what_is_put_behind_with_the_key(self) -> None:
        shown = redact_sensitive_text(redact_sensitive_text(f"Error: {_OPEN_KEY}") + _BEHIND)

        assert "Hint: retry" not in shown
        assert "exit_code: 3" not in shown

    def test_a_credential_behind_the_piece_is_still_masked_by_the_next_pass(self) -> None:
        token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"

        shown = redact_sensitive_text(redact_closed_text(f"Error: {_OPEN_KEY}") + f"\nHint: {token}")

        assert token not in shown
        assert "Hint: ghp_" in shown

    def test_closing_twice_gives_the_same_text(self) -> None:
        once = redact_closed_text(f"Error: {_OPEN_KEY}")

        assert redact_closed_text(once) == once


class TestAPieceWithoutAnOpenKey:
    @pytest.mark.parametrize(
        "text",
        [
            "plain error text",
            f"before\n{_COMPLETE_KEY}\nafter",
            "token ghp_a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8 leaked",
            "-----BEGIN CERTIFICATE-----\nMIIDdzCCAl+gAwIBAgIE\n",
        ],
    )
    def test_the_result_is_what_plain_masking_gives(self, text: str) -> None:
        assert redact_closed_text(text) == redact_sensitive_text(text)

    def test_a_complete_key_keeps_its_own_end_marker_and_hides_the_body(self) -> None:
        shown = redact_closed_text(f"before\n{_COMPLETE_KEY}")

        assert shown == f"before\n{_HEADER}\n{_REDACTED}\n{_FOOTER}"
        assert not _shows_body(shown)

    @pytest.mark.parametrize("text", ["", None])
    def test_empty_and_non_string_input_passes_through(self, text: str | None) -> None:
        assert redact_closed_text(cast("str", text)) is text


def test_a_disabled_redactor_leaves_the_text_as_it_is() -> None:
    set_redact_enabled(False)
    try:
        assert redact_closed_text(f"Error: {_OPEN_KEY}") == f"Error: {_OPEN_KEY}"
    finally:
        set_redact_enabled(True)


class TestNestedDiagnosticValues:
    """``redact_for_llm`` flattens a diagnostic value into one line of an error that other lines follow."""

    def test_a_string_that_stops_inside_a_key_does_not_take_the_next_lines(self) -> None:
        line = f" - last_output: {redact_for_llm(_OPEN_KEY)}"

        shown = redact_sensitive_text(f"{line}\n - exit_code: 3")

        assert shown.endswith("\n - exit_code: 3")
        assert not _shows_body(shown)

    def test_a_string_inside_a_container_is_closed_as_well(self) -> None:
        flat = redact_for_llm({"tail": [_OPEN_KEY], "exit_code": 3})

        shown = redact_sensitive_text(f"{flat}\n - next line")

        assert shown.endswith("\n - next line")
        assert "'exit_code': '3'" in shown
        assert not _shows_body(shown)
