"""Audit of the security code for signature, token and secret comparisons that are not constant-time.

A signature, token or secret compared with ``==`` leaks, through the time the comparison takes, how much of it a guess
got right; the product compares them with ``hmac.compare_digest``. This reads the source: timing ``hmac.compare_digest``
itself would test the interpreter, not this code, and a timing measurement is unreliable on a busy machine.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

SERVER_ROOT = Path(__file__).resolve().parents[3]
UNSAFE_COMPARISONS = (
    re.compile(r"signature\s*=="),
    re.compile(r"==\s*signature"),
    re.compile(r"token\s*==\s*['\"]"),
    re.compile(r"secret\s*==\s*['\"]"),
)
SECURITY_PATH_MARKERS = ("security", "auth", "crypto", "webhook")


def security_sources(root: Path) -> Iterator[Path]:
    """The Python files below ``root`` whose path marks them as security code, tests and the risk classifier excepted.

    Dot-folders (virtualenv, caches) are not walked.
    """
    for folder, subfolders, names in os.walk(root):
        subfolders[:] = [name for name in subfolders if not name.startswith(".") and name != "__pycache__"]
        for name in names:
            path = Path(folder) / name
            relative = path.relative_to(root).as_posix()
            if (
                name.endswith(".py")
                and any(marker in relative for marker in SECURITY_PATH_MARKERS)
                and "test_" not in relative
                and "risk_classifier" not in relative
            ):
                yield path


def has_unsafe_comparison(path: Path) -> bool:
    """Whether one line of ``path`` compares a signature, token or secret with ``==``."""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return any(pattern.search(line) for line in lines for pattern in UNSAFE_COMPARISONS)


class TestTheAuditItself:
    """The audit must flag what it is looking for, or a passing audit proves nothing."""

    @pytest.mark.parametrize(
        "line",
        [
            "if signature == expected:",
            "if expected == signature:",
            'if token == "abc":',
            "if secret == 'abc':",
        ],
    )
    def test_a_direct_comparison_is_flagged(self, tmp_path: Path, line: str) -> None:
        source = tmp_path / "webhook.py"
        source.write_text(f"def verify(signature, expected, token, secret):\n    {line}\n        return True\n")

        assert has_unsafe_comparison(source)

    def test_a_constant_time_comparison_is_not_flagged(self, tmp_path: Path) -> None:
        source = tmp_path / "webhook.py"
        source.write_text("def verify(signature, expected):\n    return hmac.compare_digest(signature, expected)\n")

        assert not has_unsafe_comparison(source)

    def test_only_files_on_a_security_path_are_audited(self, tmp_path: Path) -> None:
        for relative in ("channels/webhook_utils.py", "core/security/guard.py", "api/routes.py", "tests/test_webhook.py"):
            path = tmp_path / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("pass\n")

        audited = {path.relative_to(tmp_path).as_posix() for path in security_sources(tmp_path)}

        assert audited == {"channels/webhook_utils.py", "core/security/guard.py"}


class TestCodebaseAudit:
    """Audit codebase for unsafe signature comparisons."""

    def test_no_direct_signature_comparison(self) -> None:
        """Verify no direct == comparison for signatures in security code."""
        unsafe_files = sorted(
            path.relative_to(SERVER_ROOT).as_posix() for path in security_sources(SERVER_ROOT) if has_unsafe_comparison(path)
        )

        # All security-related files should use hmac.compare_digest
        if unsafe_files:
            pytest.fail("Found potentially unsafe signature comparisons in:\n" + "\n".join(unsafe_files))
