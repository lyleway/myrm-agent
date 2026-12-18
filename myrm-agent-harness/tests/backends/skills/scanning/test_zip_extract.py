"""Tests for zip_extract.py — safe ZIP extraction with security hardening."""

import io
import zipfile

import pytest

from myrm_agent_harness.backends.skills.scanning.zip_extract import safe_extract_zip
from tests.support.allocation_peak import peak_allocation
from tests.support.zip_fixtures import padded_member_lie


def _make_zip(files: dict[str, bytes], *, symlinks: list[str] | None = None) -> bytes:
    """Helper to create a ZIP in memory."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
        if symlinks:
            for sym_path in symlinks:
                info = zipfile.ZipInfo(sym_path)
                info.external_attr = (0o120000 << 16) | 0o777
                zf.writestr(info, "/etc/passwd")
    return buf.getvalue()


class TestSafeExtractZip:
    """Tests for safe_extract_zip."""

    def test_member_that_inflates_beyond_its_entry_never_allocates_beyond_it(self) -> None:
        # Headers claim 8 bytes (size and CRC agree); the stream really inflates to 64 MiB. The checks on declared sizes
        # pass, so only the read itself can hold the allocation to what was checked.
        zip_bytes = padded_member_lie("top/SKILL.md", b"# skill\n", 64 * 1024 * 1024)

        result, peak = peak_allocation(lambda: safe_extract_zip(zip_bytes))

        assert result == {"SKILL.md": b"# skill\n"}
        assert peak < 4 * 1024 * 1024

    def test_basic_extraction(self) -> None:
        zip_bytes = _make_zip({"top/hello.txt": b"world", "top/sub/file.py": b"print(1)"})
        result = safe_extract_zip(zip_bytes)
        assert "hello.txt" in result
        assert result["hello.txt"] == b"world"
        assert "sub/file.py" in result
        assert result["sub/file.py"] == b"print(1)"

    def test_strip_top_dir(self) -> None:
        zip_bytes = _make_zip({"myskill/SKILL.md": b"# Skill"})
        result = safe_extract_zip(zip_bytes, strip_top_dir=True)
        assert "SKILL.md" in result

    def test_no_strip_top_dir(self) -> None:
        zip_bytes = _make_zip({"myskill/SKILL.md": b"# Skill"})
        result = safe_extract_zip(zip_bytes, strip_top_dir=False)
        assert "myskill/SKILL.md" in result

    def test_skips_directories(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("top/", "")
            zf.writestr("top/file.txt", "content")
        result = safe_extract_zip(buf.getvalue())
        assert len(result) == 1
        assert "file.txt" in result

    def test_rejects_zip_bomb(self) -> None:
        large_content = b"\x00" * (1024 * 1024)
        zip_bytes = _make_zip({"top/bomb.bin": large_content})
        with pytest.raises(ValueError, match="Zip Bomb"):
            safe_extract_zip(zip_bytes, max_compression_ratio=2)

    def test_rejects_size_limit(self) -> None:
        content = b"x" * 1000
        zip_bytes = _make_zip({"top/big.txt": content})
        with pytest.raises(ValueError, match="exceeds"):
            safe_extract_zip(zip_bytes, max_total_bytes=100)

    def test_skips_symlinks(self) -> None:
        zip_bytes = _make_zip(
            {"top/safe.txt": b"safe"},
            symlinks=["top/evil_link"],
        )
        result = safe_extract_zip(zip_bytes)
        assert "safe.txt" in result
        assert "evil_link" not in result

    def test_skips_path_traversal(self) -> None:
        zip_bytes = _make_zip(
            {
                "top/safe.txt": b"safe",
                "top/../../../etc/passwd": b"root:x:0:0",
            }
        )
        result = safe_extract_zip(zip_bytes)
        assert "safe.txt" in result
        assert not any(".." in k for k in result)

    def test_forbidden_check_callback(self) -> None:
        zip_bytes = _make_zip(
            {
                "top/keep.txt": b"keep",
                "top/drop.exe": b"bad",
            }
        )
        result = safe_extract_zip(
            zip_bytes,
            forbidden_check=lambda p: p.endswith(".exe"),
        )
        assert "keep.txt" in result
        assert "drop.exe" not in result

    def test_forbidden_check_does_not_bypass_executable_detection(self) -> None:
        zip_bytes = _make_zip(
            {
                "top/.hidden/payload.bin": b"\x7fELF\x02\x01\x01\x00",
                "top/keep.txt": b"keep",
            }
        )
        with pytest.raises(ValueError, match="executable binary member"):
            safe_extract_zip(
                zip_bytes,
                forbidden_check=lambda path: any(segment.startswith(".") for segment in path.split("/")),
            )

    def test_empty_zip(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w"):
            pass
        result = safe_extract_zip(buf.getvalue())
        assert result == {}

    def test_skips_absolute_path_via_double_slash(self) -> None:
        """CVE-style: entry 'top//etc/passwd' yields '/etc/passwd' after strip."""
        zip_bytes = _make_zip(
            {
                "top/safe.txt": b"safe",
                "top//etc/passwd": b"root:x:0:0",
            }
        )
        result = safe_extract_zip(zip_bytes)
        assert "safe.txt" in result
        assert not any(k.startswith("/") for k in result)

    def test_skips_absolute_path_direct(self) -> None:
        """Entry starting with / is blocked even without strip_top_dir."""
        zip_bytes = _make_zip(
            {
                "safe.txt": b"safe",
                "/etc/shadow": b"evil",
            }
        )
        result = safe_extract_zip(zip_bytes, strip_top_dir=False)
        assert "safe.txt" in result
        assert "/etc/shadow" not in result

    def test_skips_backslash_absolute_path(self) -> None:
        """Windows-style absolute path is blocked."""
        zip_bytes = _make_zip(
            {
                "top/safe.txt": b"safe",
                "top/\\\\server\\share": b"evil",
            }
        )
        result = safe_extract_zip(zip_bytes)
        assert "safe.txt" in result
        assert not any(k.startswith("\\") for k in result)

    def test_skips_windows_drive_prefix(self) -> None:
        """Windows drive prefix (C:, D:) is blocked to prevent pathlib join escape."""
        zip_bytes = _make_zip(
            {
                "top/safe.txt": b"safe",
                "top/C:\\Windows\\evil.dll": b"evil",
            }
        )
        result = safe_extract_zip(zip_bytes)
        assert "safe.txt" in result
        assert not any(len(k) >= 2 and k[1] == ":" for k in result)

    def test_default_limits_accept_normal_zip(self) -> None:
        content = b"normal content " * 100
        zip_bytes = _make_zip({"top/file.txt": content})
        result = safe_extract_zip(zip_bytes)
        assert "file.txt" in result

    def test_rejects_entry_count_limit(self) -> None:
        zip_bytes = _make_zip({f"top/file-{i}.txt": b"x" for i in range(5)})
        with pytest.raises(ValueError, match="too many entries"):
            safe_extract_zip(zip_bytes, max_entries=4)

    def test_allows_entry_count_at_limit(self) -> None:
        zip_bytes = _make_zip({f"top/file-{i}.txt": b"x" for i in range(4)})
        result = safe_extract_zip(zip_bytes, max_entries=4)
        assert len(result) == 4

    def test_default_entry_limit_allows_normal_archives(self) -> None:
        zip_bytes = _make_zip({f"top/file-{i}.txt": b"x" for i in range(10)})
        result = safe_extract_zip(zip_bytes)
        assert len(result) == 10

    def test_rejects_executable_binary_member(self) -> None:
        zip_bytes = _make_zip(
            {
                "top/safe.txt": b"safe",
                "top/payload.bin": b"\x7fELF\x02\x01\x01\x00",
            }
        )
        with pytest.raises(ValueError, match="executable binary member"):
            safe_extract_zip(zip_bytes)
