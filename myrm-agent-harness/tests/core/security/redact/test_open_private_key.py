"""A private key cut before its end marker: the body behind the header is masked to the end of the text."""

from __future__ import annotations

import logging

import pytest

from myrm_agent_harness.core.security.redact import RedactingFormatter, redact_file_text, redact_sensitive_text
from myrm_agent_harness.core.security.redact.bounded_replace import _CHUNK_OVERLAP, _REDACT_REGEX_CHUNK_SIZE
from tests.support.fake_secrets import key_body_lines

_REDACTED = "...redacted..."
_LOG_LINES = "2026-11-30 10:00:01 INFO worker handled a request\n" * 1_500

# (marker kind, body characters, line width): the sizes of the keys `openssl` and `ssh-keygen` write.
_KEYS = [
    pytest.param("RSA PRIVATE KEY", 2_360, 64, id="rsa-3072"),
    pytest.param("RSA PRIVATE KEY", 3_130, 64, id="rsa-4096"),
    pytest.param("OPENSSH PRIVATE KEY", 2_520, 70, id="openssh-rsa-3072"),
    pytest.param("PRIVATE KEY", 1_620, 64, id="pkcs8-rsa-2048"),
    pytest.param("ENCRYPTED PRIVATE KEY", 1_900, 64, id="pkcs8-encrypted"),
    pytest.param("EC PRIVATE KEY", 220, 64, id="ec-p256"),
]


def _key(kind: str, chars: int, width: int) -> tuple[str, list[str], str]:
    """The header, the body lines and the end marker of a fake key."""
    return f"-----BEGIN {kind}-----", key_body_lines(chars, width, seed=chars), f"-----END {kind}-----"


class TestAKeyCutBeforeItsEndMarker:
    @pytest.mark.parametrize(("kind", "chars", "width"), _KEYS)
    def test_the_body_is_masked_and_the_header_stays(self, kind: str, chars: int, width: int) -> None:
        header, lines, _ = _key(kind, chars, width)

        assert redact_sensitive_text("\n".join([header, *lines])) == f"{header}\n{_REDACTED}"

    def test_a_line_cut_in_half_is_masked_too(self) -> None:
        header, lines, _ = _key("RSA PRIVATE KEY", 2_360, 64)

        assert redact_sensitive_text("\n".join([header, *lines])[:-20]) == f"{header}\n{_REDACTED}"

    def test_the_text_before_the_header_stays(self) -> None:
        header, lines, _ = _key("RSA PRIVATE KEY", 2_360, 64)
        before = "Error: cat id_rsa failed\nstdout:\n"

        assert redact_sensitive_text(before + "\n".join([header, *lines])) == f"{before}{header}\n{_REDACTED}"

    def test_a_body_on_the_header_line_is_masked(self) -> None:
        header, lines, _ = _key("RSA PRIVATE KEY", 2_360, 64)

        assert redact_sensitive_text(f"stdout: {header}{lines[0]}\n{lines[1]}") == f"stdout: {header}\n{_REDACTED}"

    def test_a_footer_before_the_header_does_not_close_it(self) -> None:
        header, lines, footer = _key("RSA PRIVATE KEY", 2_360, 64)

        assert redact_sensitive_text("\n".join([footer, header, *lines])) == f"{footer}\n{header}\n{_REDACTED}"

    def test_prose_after_a_lone_header_is_masked_to_the_end(self) -> None:
        """The text after a lone header is not told apart from key body: a key cut anywhere must not show a line."""
        text = "Paste the whole -----BEGIN PRIVATE KEY----- block.\nThe next section describes the options."

        assert redact_sensitive_text(text) == f"Paste the whole -----BEGIN PRIVATE KEY-----\n{_REDACTED}"

    @pytest.mark.parametrize(("kind", "chars", "width"), _KEYS)
    def test_masking_twice_changes_nothing(self, kind: str, chars: int, width: int) -> None:
        header, lines, _ = _key(kind, chars, width)
        once = redact_sensitive_text("\n".join(["Error:", header, *lines]))

        assert redact_sensitive_text(once) == once


class TestAKeyWithItsEndMarker:
    def test_a_closed_block_keeps_both_markers_and_the_text_after_it(self) -> None:
        header, lines, footer = _key("RSA PRIVATE KEY", 2_360, 64)

        assert redact_sensitive_text("\n".join([header, *lines, footer, "after the key"])) == (
            f"{header}\n{_REDACTED}\n{footer}\nafter the key"
        )

    def test_a_closed_block_then_an_open_one(self) -> None:
        header, lines, footer = _key("RSA PRIVATE KEY", 2_360, 64)
        open_header, open_lines, _ = _key("OPENSSH PRIVATE KEY", 2_520, 70)
        text = "\n".join([header, *lines, footer, "between the keys", open_header, *open_lines])

        assert redact_sensitive_text(text) == (
            f"{header}\n{_REDACTED}\n{footer}\nbetween the keys\n{open_header}\n{_REDACTED}"
        )

    @pytest.mark.parametrize("text", ["-----END RSA PRIVATE KEY-----\nplain line", "no key here\nplain line"])
    def test_a_text_without_a_header_is_not_touched(self, text: str) -> None:
        assert redact_sensitive_text(text) == text


class TestALongText:
    """A text over the chunk threshold has its complete blocks matched chunk by chunk; the open key is found in the whole."""

    def test_a_key_cut_at_the_end_of_a_long_text(self) -> None:
        header, lines, _ = _key("RSA PRIVATE KEY", 2_360, 64)
        text = _LOG_LINES + "\n".join([header, *lines])
        assert len(text) > 2 * _REDACT_REGEX_CHUNK_SIZE

        assert redact_sensitive_text(text) == f"{_LOG_LINES}{header}\n{_REDACTED}"

    def test_a_key_early_in_a_long_text_masks_the_rest(self) -> None:
        header, lines, _ = _key("RSA PRIVATE KEY", 2_360, 64)
        text = "\n".join([header, *lines]) + "\n" + _LOG_LINES
        assert len(text) > 2 * _REDACT_REGEX_CHUNK_SIZE

        assert redact_sensitive_text(text) == f"{header}\n{_REDACTED}"

    @pytest.mark.xfail(strict=True, reason="a complete block that ends past the window of the chunk it starts in stays")
    def test_a_complete_key_longer_than_the_chunk_overlap_is_masked(self) -> None:
        header, lines, footer = _key("RSA PRIVATE KEY", 6_380, 64)
        block = "\n".join([header, *lines, footer])
        assert len(block) > _CHUNK_OVERLAP
        start = _REDACT_REGEX_CHUNK_SIZE + _CHUNK_OVERLAP - len(block) + 1  # one character past the window of its chunk
        before, after = _LOG_LINES[:start], "\n" + _LOG_LINES[:_REDACT_REGEX_CHUNK_SIZE]

        assert redact_sensitive_text(before + block + after) == f"{before}{header}\n{_REDACTED}\n{footer}{after}"


class TestTheTextsOtherToolsShow:
    @pytest.mark.parametrize("path", ["a.py", "key.pem", "notes.md"])
    def test_a_file_window_cut_inside_a_key(self, path: str) -> None:
        header, lines, _ = _key("RSA PRIVATE KEY", 2_360, 64)

        assert redact_file_text(path, "\n".join([header, *lines[:20]])) == f"{header}\n{_REDACTED}"

    def test_a_log_line_cut_inside_a_key(self) -> None:
        header, lines, _ = _key("RSA PRIVATE KEY", 2_360, 64)
        sampled = ("Error: command failed\n" + "\n".join([header, *lines]))[:300]
        record = logging.LogRecord(
            "tools", logging.WARNING, __file__, 1, "Tool failed [%s]: %s", ("bash", sampled), None
        )

        shown = RedactingFormatter().format(record)

        assert header in shown
        assert not any(line[:30] in shown for line in lines)
