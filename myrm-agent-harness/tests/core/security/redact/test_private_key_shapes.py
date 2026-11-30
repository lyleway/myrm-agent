"""A private key that is not a PEM block of a kind with a marker line of its own: PGP, age, PuTTY, the base64 of a PEM file.

Each shape is found by what marks it and masked whole, wherever it lies in a text and however long the text is.
"""

from __future__ import annotations

import base64
import random
import time
from collections.abc import Callable

import pytest

from myrm_agent_harness.core.security.redact import redact_file_text, redact_sensitive_text
from myrm_agent_harness.core.security.redact.bounded_replace import _REDACT_REGEX_CHUNK_THRESHOLD
from myrm_agent_harness.core.security.redact.private_keys import _redact_private_keys
from tests.support.fake_secrets import key_body_lines

_REDACTED = "...redacted..."
_BECH32 = "QPZRY9X8GF2TVDW0S3JN54KHCE6MUA7L"
_AGE_MARKER = "AGE-SECRET-KEY-"
_MAC = "ab" * 32
_BUDGET_SECONDS = 2.0

# 50 characters a line, so a start that is a multiple of 50 puts a key at the head of a line.
_LOG_LINES = "2026-11-30 10:00:01 INFO worker handled a request\n" * 1_500

# The kinds of PEM file a base64 value can hold: `ssh-keygen`, `openssl` and `kubectl` write all of them.
_PEM_KINDS = ["PRIVATE KEY", "RSA PRIVATE KEY", "EC PRIVATE KEY", "OPENSSH PRIVATE KEY", "ENCRYPTED PRIVATE KEY"]


def _age_key(seed: int, tail_chars: int = 58) -> str:
    """A fake age secret key; the tail is drawn at call time, so no source line holds a key."""
    rng = random.Random(seed)
    return f"{_AGE_MARKER}1" + "".join(rng.choice(_BECH32) for _ in range(tail_chars))


def _pgp_parts() -> tuple[str, list[str], str]:
    """The opening line, the lines between the markers (armor header, body, checksum) and the closing line."""
    inner = ["Version: GnuPG v2", "", *key_body_lines(3_000, 64, seed=11), "=Zk3f"]
    return "-----BEGIN PGP PRIVATE KEY BLOCK-----", inner, "-----END PGP PRIVATE KEY BLOCK-----"


def _putty_parts() -> tuple[list[str], list[str], list[str]]:
    """The lines before the private lines (the last is their count), the private lines, and the lines after them."""
    public = key_body_lines(300, 64, seed=21)
    private = key_body_lines(400, 64, seed=22)
    head = [
        "PuTTY-User-Key-File-3: ssh-ed25519",
        "Encryption: none",
        "Comment: key",
        f"Public-Lines: {len(public)}",
        *public,
        f"Private-Lines: {len(private)}",
    ]
    return head, private, [f"Private-MAC: {_MAC}"]


def _pem_file(kind: str) -> str:
    return "\n".join([f"-----BEGIN {kind}-----", *key_body_lines(1_600, 64, seed=31), f"-----END {kind}-----"]) + "\n"


def _base64_of(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


def _wrapped(value: str, width: int) -> list[str]:
    return [value[start : start + width] for start in range(0, len(value), width)]


class TestAPgpKeyBlock:
    def test_a_closed_block_keeps_both_markers_and_the_text_around_it(self) -> None:
        header, inner, footer = _pgp_parts()

        assert redact_sensitive_text("\n".join(["gpg output", header, *inner, footer, "after"])) == (
            f"gpg output\n{header}\n{_REDACTED}\n{footer}\nafter"
        )

    def test_a_block_cut_before_its_end_marker_is_masked_to_the_end(self) -> None:
        header, inner, _ = _pgp_parts()

        assert redact_sensitive_text("\n".join([header, *inner])) == f"{header}\n{_REDACTED}"

    @pytest.mark.parametrize("kind", ["PUBLIC KEY BLOCK", "MESSAGE", "SIGNATURE"])
    def test_a_block_that_is_not_a_private_key_is_not_touched(self, kind: str) -> None:
        body = key_body_lines(900, 64, seed=12)
        text = "\n".join([f"-----BEGIN PGP {kind}-----", *body, "=Zk3f", f"-----END PGP {kind}-----"])

        assert _redact_private_keys(text) == text


class TestAnAgeSecretKey:
    def test_the_key_is_masked_and_its_marker_stays(self) -> None:
        text = f"# created: 2026-11-30\n# public key: age1qqqqqqqq\n{_age_key(1)}\n"

        assert redact_sensitive_text(text) == (
            f"# created: 2026-11-30\n# public key: age1qqqqqqqq\n{_AGE_MARKER}{_REDACTED}\n"
        )

    def test_every_key_of_a_text_is_masked(self) -> None:
        text = f"identity: {_age_key(1)}\nrecipient: {_age_key(2)} done"

        assert redact_sensitive_text(text) == (
            f"identity: {_AGE_MARKER}{_REDACTED}\nrecipient: {_AGE_MARKER}{_REDACTED} done"
        )

    def test_a_shorter_run_is_no_key(self) -> None:
        text = f"id: {_age_key(1, tail_chars=57)}"

        assert _redact_private_keys(text) == text

    def test_a_character_outside_the_alphabet_is_no_key(self) -> None:
        key = _age_key(1)
        text = f"id: {key[:30]}B{key[31:]}"  # bech32 has no `B`

        assert _redact_private_keys(text) == text

    def test_a_public_recipient_is_not_touched(self) -> None:
        text = "recipient: age1" + "q" * 58

        assert _redact_private_keys(text) == text


class TestAPuttyKeyFile:
    def test_the_private_lines_are_masked_and_the_rest_of_the_file_stays(self) -> None:
        head, private, tail = _putty_parts()

        assert redact_sensitive_text("\n".join([*head, *private, *tail])) == "\n".join([*head, _REDACTED, *tail])

    def test_windows_line_ends_are_read_too(self) -> None:
        head, private, tail = _putty_parts()

        masked = _redact_private_keys("\r\n".join([*head, *private, *tail, ""]))

        assert masked == "\r\n".join([*head, _REDACTED, *tail, ""])

    def test_the_count_bounds_the_lines_taken(self) -> None:
        head, private, tail = _putty_parts()
        head[-1] = "Private-Lines: 2"

        masked = _redact_private_keys("\n".join([*head, *private[:3], *tail]))

        assert masked == "\n".join([*head, _REDACTED, private[2], *tail])

    def test_a_count_larger_than_the_lines_there_are_keeps_the_next_field_whole(self) -> None:
        head, private, tail = _putty_parts()
        head[-1] = "Private-Lines: 9999"

        assert _redact_private_keys("\n".join([*head, *private, *tail])) == "\n".join([*head, _REDACTED, *tail])

    def test_a_header_with_no_base64_line_under_it_is_not_touched(self) -> None:
        text = "The file says Private-Lines: 3\nPrivate-Lines: 3\nnot base64 at all, just text"

        assert _redact_private_keys(text) == text


class TestTheBase64OfAPemKey:
    @pytest.mark.parametrize("kind", _PEM_KINDS)
    def test_a_kubeconfig_field_is_masked(self, kind: str) -> None:
        value = _base64_of(_pem_file(kind))
        text = f"users:\n- name: admin\n  user:\n    client-key-data: {value}\n"

        assert redact_sensitive_text(text) == f"users:\n- name: admin\n  user:\n    client-key-data: {_REDACTED}\n"

    @pytest.mark.parametrize(
        "template",
        ['{{"client-key-data": "{}", "next": 1}}', "tls.key: {}\ntls.crt: x", "key blob: {} end", "{}"],
        ids=["json", "yaml", "log-line", "bare"],
    )
    def test_the_value_is_masked_wherever_it_stands(self, template: str) -> None:
        value = _base64_of(_pem_file("PRIVATE KEY"))

        assert _redact_private_keys(template.format(value)) == template.format(_REDACTED)

    @pytest.mark.parametrize("width", [64, 76])
    @pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
    def test_a_dump_the_encoder_wrapped_is_masked_whole(self, width: int, newline: str) -> None:
        dump = newline.join(_wrapped(_base64_of(_pem_file("RSA PRIVATE KEY")), width))

        masked = _redact_private_keys(f"$ base64 key.pem{newline}{dump}{newline}$ echo done{newline}")

        assert masked == f"$ base64 key.pem{newline}{_REDACTED}{newline}$ echo done{newline}"

    def test_a_dump_whose_last_line_is_as_wide_as_the_others_is_masked_whole(self) -> None:
        full_width_lines = _wrapped(_base64_of(_pem_file("RSA PRIVATE KEY")), 64)[:-1]

        masked = _redact_private_keys("\n".join([*full_width_lines, "after the dump"]))

        assert masked == f"{_REDACTED}\nafter the dump"

    def test_a_short_base64_line_behind_full_lines_is_read_as_the_last_line_of_the_dump(self) -> None:
        """The encoder's last line is the one shorter than the rest; a word on a line of its own cannot be told from it."""
        full_width_lines = _wrapped(_base64_of(_pem_file("RSA PRIVATE KEY")), 64)[:-1]

        assert _redact_private_keys("\n".join([*full_width_lines, "done", "next"])) == f"{_REDACTED}\nnext"

    def test_the_line_after_a_one_line_value_stays(self) -> None:
        """A base64 line that follows a single-line value is not the rest of a wrapped dump."""
        other = _base64_of("a line of base64 that is not a key")

        masked = _redact_private_keys(f"{_base64_of(_pem_file('PRIVATE KEY'))}\n{other}\n")

        assert masked == f"{_REDACTED}\n{other}\n"

    @pytest.mark.parametrize("kind", ["CERTIFICATE", "PUBLIC KEY", "RSA PUBLIC KEY"])
    def test_a_certificate_or_a_public_key_is_not_touched(self, kind: str) -> None:
        text = f"certificate-authority-data: {_base64_of(_pem_file(kind))}\n"

        assert _redact_private_keys(text) == text

    def test_a_value_that_only_starts_like_a_pem_file_is_not_touched(self) -> None:
        text = f"data: {_base64_of('-----BEGIN ' + 'A' * 60)}"

        assert _redact_private_keys(text) == text


def _pgp() -> tuple[str, str]:
    header, inner, footer = _pgp_parts()
    return "\n".join([header, *inner, footer]), f"{header}\n{_REDACTED}\n{footer}"


def _age() -> tuple[str, str]:
    return f"identity: {_age_key(3)}", f"identity: {_AGE_MARKER}{_REDACTED}"


def _putty() -> tuple[str, str]:
    head, private, tail = _putty_parts()
    return "\n".join([*head, *private, *tail]), "\n".join([*head, _REDACTED, *tail])


def _kubeconfig() -> tuple[str, str]:
    return f"client-key-data: {_base64_of(_pem_file('PRIVATE KEY'))}", f"client-key-data: {_REDACTED}"


def _wrapped_dump() -> tuple[str, str]:
    return "\n".join(_wrapped(_base64_of(_pem_file("RSA PRIVATE KEY")), 76)), _REDACTED


# Each builds a text that holds one key, and what masking leaves of it.
_SHAPES = [
    pytest.param(_pgp, id="pgp"),
    pytest.param(_age, id="age"),
    pytest.param(_putty, id="putty"),
    pytest.param(_kubeconfig, id="kubeconfig"),
    pytest.param(_wrapped_dump, id="wrapped-dump"),
]


class TestInALongText:
    """The scan reads the whole text, so no chunk window decides how much of a key a text shows."""

    @pytest.mark.parametrize("start", [0, 9_000, 16_350, 20_450, 32_700])
    @pytest.mark.parametrize("build", _SHAPES)
    def test_a_key_is_masked_wherever_it_lies(self, build: Callable[[], tuple[str, str]], start: int) -> None:
        key, masked_key = build()
        before, after = _LOG_LINES[:start], "\n" + _LOG_LINES[:_REDACT_REGEX_CHUNK_THRESHOLD]
        assert len(before + key + after) > _REDACT_REGEX_CHUNK_THRESHOLD

        assert redact_sensitive_text(before + key + after) == before + masked_key + after


class TestTheOtherWaysATextIsShown:
    @pytest.mark.parametrize("build", _SHAPES)
    def test_a_file_view_masks_the_key(self, build: Callable[[], tuple[str, str]]) -> None:
        key, masked_key = build()

        assert redact_file_text("notes.txt", f"top\n{key}\nbottom") == f"top\n{masked_key}\nbottom"

    @pytest.mark.parametrize("build", _SHAPES)
    def test_masking_twice_changes_nothing(self, build: Callable[[], tuple[str, str]]) -> None:
        once = redact_sensitive_text(f"Error:\n{build()[0]}")

        assert redact_sensitive_text(once) == once


class TestTheCostStaysLinear:
    """Each shape is one forward scan, so a text made of markers costs as much as the length of the text."""

    @pytest.mark.parametrize(
        "unit",
        [
            "-----BEGIN PRIVATE KEY-----\n",
            "-----BEGIN " + "A " * 20 + "PRIVATE KEY\n",
            "Private-Lines: 9999\n",
            _base64_of("-----BEGIN PRIVATE KEY-----") + "\n",
            f"{_AGE_MARKER}1" + "Q" * 57 + "\n",
        ],
        ids=["unterminated-headers", "header-runs", "putty-headers", "base64-prefixes", "short-age-keys"],
    )
    def test_a_megabyte_of_markers(self, unit: str) -> None:
        text = unit * (1_000_000 // len(unit))

        start = time.process_time()
        _redact_private_keys(text)

        assert time.process_time() - start < _BUDGET_SECONDS
