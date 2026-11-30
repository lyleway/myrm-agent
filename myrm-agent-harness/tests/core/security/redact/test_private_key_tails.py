"""The tail of a private key: a text that starts inside an armored block.

The ``tail`` of a key file, and the end of an output whose first lines were cut away, show the last lines of the body
and the end marker, with no header.  The base64 lines right above an end marker that stands alone on its line are that
body: they are masked and the marker stays.
"""

from __future__ import annotations

import time

import pytest

from myrm_agent_harness.core.security.redact import redact_file_text, redact_sensitive_text
from myrm_agent_harness.core.security.redact.bounded_replace import _REDACT_REGEX_CHUNK_THRESHOLD
from myrm_agent_harness.core.security.redact.private_keys import _redact_private_keys
from tests.support.fake_secrets import key_body_lines

_REDACTED = "...redacted..."
_END = "-----END PRIVATE KEY-----"
_BUDGET_SECONDS = 2.0
_KINDS = ["PRIVATE KEY", "RSA PRIVATE KEY", "EC PRIVATE KEY", "OPENSSH PRIVATE KEY", "ENCRYPTED PRIVATE KEY"]

# 50 characters a line, so a start that is a multiple of 50 puts a tail at the head of a line.
_LOG_LINES = "2026-11-30 10:00:01 INFO worker handled a request\n" * 1_500


def _tail(count: int = 7, seed: int = 1) -> list[str]:
    """The last ``count`` lines of a fake key body; the first of them is as wide as the others."""
    return key_body_lines(64 * count, 64, seed=seed)


class TestTheLinesAboveALoneEndMarker:
    @pytest.mark.parametrize("kind", _KINDS)
    def test_the_body_lines_are_masked_and_the_marker_and_the_text_around_it_stay(self, kind: str) -> None:
        text = "\n".join(["[truncated 12345 chars]", *_tail(), f"-----END {kind}-----", "progress 1", "progress 2"])

        assert redact_sensitive_text(text) == (
            f"[truncated 12345 chars]\n{_REDACTED}\n-----END {kind}-----\nprogress 1\nprogress 2"
        )

    def test_a_single_line_above_the_marker_is_masked(self) -> None:
        assert _redact_private_keys("\n".join([*_tail(1), _END])) == f"{_REDACTED}\n{_END}"

    def test_the_last_line_of_the_body_may_be_short_and_padded(self) -> None:
        text = "\n".join([*_tail(3), "AQAB==", _END])

        assert _redact_private_keys(text) == f"{_REDACTED}\n{_END}"

    def test_a_pgp_tail_takes_its_checksum_line_too(self) -> None:
        footer = "-----END PGP PRIVATE KEY BLOCK-----"

        assert _redact_private_keys("\n".join([*_tail(), "=Zk3f", footer])) == f"{_REDACTED}\n{footer}"

    def test_windows_line_ends_are_read_too(self) -> None:
        masked = _redact_private_keys("\r\n".join(["output:", *_tail(), _END, ""]))

        assert masked == f"output:\r\n{_REDACTED}\n{_END}\r\n"

    def test_a_marker_with_blanks_around_it_is_read(self) -> None:
        assert _redact_private_keys("\n".join([*_tail(), f"  {_END}\t "])) == f"{_REDACTED}\n  {_END}\t "

    def test_the_lines_of_a_yaml_block_are_indented_and_masked(self) -> None:
        """A file view that starts inside a ``key: |`` block shows indented body lines and an indented end marker."""
        text = "\n".join(["tls:", *(f"    {line}" for line in _tail()), f"    {_END}", "other: 1"])

        assert _redact_private_keys(text) == f"tls:\n{_REDACTED}\n    {_END}\nother: 1"

    def test_body_lines_that_end_in_blanks_are_masked(self) -> None:
        text = "\n".join([f"{line}{blanks}" for line, blanks in zip(_tail(4), [" ", "\t", "  ", " \t"], strict=True)])

        assert _redact_private_keys(f"{text}\n{_END}") == f"{_REDACTED}\n{_END}"

    def test_every_tail_of_a_text_is_masked(self) -> None:
        text = "\n".join([*_tail(seed=1), _END, "progress 1", *_tail(seed=2), _END, "progress 2"])

        assert _redact_private_keys(text) == f"{_REDACTED}\n{_END}\nprogress 1\n{_REDACTED}\n{_END}\nprogress 2"

    def test_a_tail_after_a_closed_block_is_masked_and_the_block_is_read_once(self) -> None:
        block = "\n".join(["-----BEGIN PRIVATE KEY-----", *_tail(20, seed=3), _END])
        text = "\n".join([block, "between the two keys", *_tail(seed=4), _END, "after"])

        assert _redact_private_keys(text) == (
            f"-----BEGIN PRIVATE KEY-----\n{_REDACTED}\n{_END}\nbetween the two keys\n{_REDACTED}\n{_END}\nafter"
        )

    def test_a_word_on_the_line_above_the_first_body_line_is_read_as_part_of_the_body(self) -> None:
        """The first line of a tail can be cut short, and a cut line cannot be told from a word: a key left in view costs
        more than a word masked."""
        text = "\n".join(["done", *_tail(), _END, "next"])

        assert _redact_private_keys(text) == f"{_REDACTED}\n{_END}\nnext"

    def test_the_run_ends_at_the_first_line_that_is_not_base64(self) -> None:
        text = "\n".join(["$ tail -n 8 key.pem", "id_rsa.pub", *_tail(), _END])

        assert _redact_private_keys(text) == f"$ tail -n 8 key.pem\nid_rsa.pub\n{_REDACTED}\n{_END}"


class TestWhatIsNoTail:
    @pytest.mark.parametrize(
        "text",
        [
            _END,
            f"{_END}\nprogress 1",
            f"the key ends here:\n{_END}",
            f"```\n{_END}",
            f"abcdEFGH12345678\n\n{_END}",
            f"abcdEFGH12345678\n \t \n{_END}",
            f"abcdEFGH12345678 has a space\n{_END}",
        ],
        ids=[
            "alone",
            "first-line",
            "prose-above",
            "code-fence-above",
            "blank-line-above",
            "blanks-line-above",
            "words-above",
        ],
    )
    def test_an_end_marker_with_no_body_line_directly_above_is_not_touched(self, text: str) -> None:
        assert _redact_private_keys(text) == text

    @pytest.mark.parametrize(
        "line",
        [f'PEM_END = "{_END}"', f"found {_END} in the log", f"{_END} trailing", f"base64 {_END}"],
        ids=["quoted", "prose-before", "text-after", "word-before"],
    )
    def test_a_marker_inside_a_line_is_not_read_as_a_tail(self, line: str) -> None:
        text = "\n".join([*_tail(), line])

        assert _redact_private_keys(text) == text

    @pytest.mark.parametrize("kind", ["CERTIFICATE", "PUBLIC KEY", "PGP PUBLIC KEY BLOCK", "RSA PUBLIC KEY"])
    def test_the_end_marker_of_a_certificate_or_a_public_key_is_not_read(self, kind: str) -> None:
        text = "\n".join([*_tail(), f"-----END {kind}-----"])

        assert _redact_private_keys(text) == text


class TestInALongText:
    @pytest.mark.parametrize("start", [0, 9_000, 16_350, 20_450, 32_700])
    def test_a_tail_is_masked_wherever_it_lies(self, start: int) -> None:
        tail = "\n".join([*_tail(), _END])
        before, after = _LOG_LINES[:start], "\n" + _LOG_LINES[:_REDACT_REGEX_CHUNK_THRESHOLD]
        assert len(before + tail + after) > _REDACT_REGEX_CHUNK_THRESHOLD

        assert redact_sensitive_text(before + tail + after) == before + f"{_REDACTED}\n{_END}" + after

    def test_a_file_view_masks_the_tail(self) -> None:
        masked = redact_file_text("notes.txt", "\n".join(["# notes", *_tail(), _END, "bottom"]))

        assert masked == f"# notes\n{_REDACTED}\n{_END}\nbottom"

    def test_masking_twice_changes_nothing(self) -> None:
        once = redact_sensitive_text("\n".join(["Error:", *_tail(), _END]))

        assert redact_sensitive_text(once) == once


class TestTheCostStaysLinear:
    """A walk reads each line once, and stops at the end marker above it, so a text made of tails costs its length."""

    @pytest.mark.parametrize(
        "text",
        [
            ("\n".join([*_tail(1), _END]) + "\n") * 8_000,
            "\n".join(["AAAA"] * 200_000 + [_END]),
            "\n".join([*_tail(15_000), _END]),
        ],
        ids=["many-end-markers", "many-short-lines", "one-long-run"],
    )
    def test_a_megabyte_of_body_lines_and_markers(self, text: str) -> None:
        start = time.process_time()
        _redact_private_keys(text)

        assert time.process_time() - start < _BUDGET_SECONDS
