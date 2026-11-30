"""Generic filesystem path safety primitives.

Dangerous system roots, Windows device names and network-share spellings, the home spelling,
boundary enforcement and traversal-safe joining. This module knows nothing
about *which files a product protects* — that policy lives in the sibling `rules` module,
so tooling that only needs to resolve a path safely does not pull protection policy into scope.

[INPUT]
- path.containment::deny_form, is_canonical_subpath (POS: Prefix containment of paths that are already canonical, and the spelling every refusing comparison reads)
- path.path_coercion::is_content_not_path, is_oversized_path (POS: Path coercion and content disambiguation — the type guard in front of every path check)
- (otherwise stdlib only: os, platform, stat, pathlib)

[OUTPUT]
- DANGEROUS_PATHS: frozenset[str] — normalised dangerous root paths
- BLOCKED_DEVICE_NAMES: frozenset[str] — Windows reserved device names (enforced on Windows only)
- is_within_boundary(target, boundary) -> bool — boundary check immune to symlink escape
- safe_join_path(base_dir, user_input) -> Path — secure path resolution against traversal
- is_dangerous_path(path) -> bool — unified check function (path inside a dangerous root; read in the deny form on macOS/Windows)
- covers_dangerous_path(path) -> bool — path equals or contains a dangerous root (grant too broad; read in the deny form on macOS/Windows)
- is_network_or_nt_path(path) -> bool — network share or NT-namespace spelling, judged on the text alone (no filesystem call)
- network_path_refusal(path) -> str — the refusal text every gate gives a path ``is_network_or_nt_path`` flags
- expand_home(path) -> str — a bare leading ``~`` expanded to the user's home, every other spelling unchanged
- is_special_file(path, *, follow_symlinks) -> bool — whether the path is a character or block device, a FIFO or a socket on disk
- is_blocked_device_path(path) -> bool — pre-IO check: device names, device and network namespaces, then lstat and realpath

[POS]
Generic filesystem path safety — no product protection policy.
"""

from __future__ import annotations

import os
import platform
import stat
from pathlib import Path

from myrm_agent_harness.core.security.path.containment import deny_form, is_canonical_subpath
from myrm_agent_harness.core.security.path.path_coercion import is_content_not_path, is_oversized_path

__all__ = (
    "BLOCKED_DEVICE_NAMES",
    "DANGEROUS_PATHS",
    "covers_dangerous_path",
    "expand_home",
    "is_blocked_device_path",
    "is_dangerous_path",
    "is_network_or_nt_path",
    "is_special_file",
    "is_within_boundary",
    "network_path_refusal",
    "safe_join_path",
)

# ---------------------------------------------------------------------------
# Dangerous path roots (normalised at import time)
# ---------------------------------------------------------------------------

_UNIX_SYSTEM_ROOTS: tuple[str, ...] = (
    "/etc",
    "/sys",
    "/proc",
    "/dev",
    "/root",
    "/boot",
    "/var/log",
)

_USER_SENSITIVE_DIRS: tuple[str, ...] = (
    "~/.ssh",
    "~/.gnupg",
    "~/.gpg",
    "~/.aws",
    "~/.config/gcloud",
    "~/.azure",
    "~/.config",
    "~/.docker",
    "~/.kube",
    "~/.bash_history",
    "~/.zsh_history",
)

_WIN_SYSTEM_ROOTS: tuple[str, ...] = (
    "C:\\Windows\\System32",
    "C:\\Windows\\SysWOW64",
    "C:\\Windows",
    "C:\\Program Files",
    "C:\\ProgramData",
)


def _build_dangerous_paths() -> frozenset[str]:
    """Build normalised set of dangerous path roots at import time."""
    roots: set[str] = set()
    for p in _UNIX_SYSTEM_ROOTS:
        roots.add(os.path.realpath(p))
    for p in _USER_SENSITIVE_DIRS:
        roots.add(os.path.realpath(os.path.expanduser(p)))
    if platform.system() == "Windows":
        for p in _WIN_SYSTEM_ROOTS:
            roots.add(os.path.realpath(p))
    return frozenset(roots)


DANGEROUS_PATHS: frozenset[str] = _build_dangerous_paths()
"""Normalised absolute paths that are considered dangerous.

Used by both ``types.PathPolicy`` (Layer 2.5) and
``path_validator.PathValidator`` (file-operation layer).
"""

# ``COM¹``-``COM³`` and ``LPT¹``-``LPT³`` (superscript digits) are device names beside ``COM1``-``COM9`` and
# ``LPT1``-``LPT9``, and ``CONIN$`` / ``CONOUT$`` are the console handles.
_DEVICE_DIGITS = "123456789\u00b9\u00b2\u00b3"

BLOCKED_DEVICE_NAMES: frozenset[str] = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"{device}{digit}" for device in ("COM", "LPT") for digit in _DEVICE_DIGITS}
)
"""Windows reserved device names, upper-case (matched case-insensitively, with or without an extension or ``:``)."""

# The forward-slash spellings of the Win32 device namespaces, refused on every host. The backslash spellings are
# network-path syntax and fall under ``is_network_or_nt_path``.
_DEVICE_NAMESPACE_FORWARD_PREFIXES: tuple[str, ...] = ("//./", "//?/")

# Absolute spellings only. A workspace-relative ``dev/notes.txt`` is an ordinary project file; a relative path that
# really reaches a special filesystem (the process runs in ``/``, or a symlink points into it) is caught by the
# ``lstat`` and ``realpath`` checks in ``is_blocked_device_path``.
_POSIX_SPECIAL_FILESYSTEM_ROOTS: tuple[str, ...] = ("/dev", "/proc", "/sys")

_POSIX_SPECIAL_FILESYSTEM_PREFIXES: tuple[str, ...] = tuple(f"{root}/" for root in _POSIX_SPECIAL_FILESYSTEM_ROOTS)

# ``CON``/``AUX``/``NUL``... are reserved only by Windows; elsewhere ``docs/aux.md`` is a normal file.
_IS_WINDOWS = os.name == "nt"

# ---------------------------------------------------------------------------
# Network shares and NT namespaces (decided on the text, before any filesystem call)
# ---------------------------------------------------------------------------


def is_network_or_nt_path(path: str) -> bool:
    r"""Whether *path* is spelled as a network share or in a Windows NT namespace, judged on the text alone.

    Opening such a path on Windows connects to the host it names and sends the user's credentials, so a path a
    prompt injection supplies must be refused before the first ``stat`` or ``resolve``. The backslash spellings are
    Windows syntax on every host: ``\\host\share``, the extended-length and device namespaces ``\\?\`` and ``\\.\``,
    and the NT object prefix ``\??\``. Two leading slashes are an ordinary absolute path on POSIX (``//tmp`` exists
    on macOS), so only a Windows host reads them as a share. There, any run of two or more leading separators of
    either kind is refused, so the answer does not depend on how Windows treats the extra ones.
    """
    cleaned = path.strip()
    if cleaned.startswith(("\\\\", "\\??\\")):
        return True
    return _IS_WINDOWS and cleaned.replace("\\", "/").startswith("//")


def network_path_refusal(path: str) -> str:
    """The refusal every gate gives a path ``is_network_or_nt_path`` flags: what is refused and the way out."""
    return (
        f"Network share and NT namespace paths are not accessible: {path}. "
        "Use a path inside the workspace or a mapped drive letter."
    )


# ---------------------------------------------------------------------------
# Home spelling (the one tilde form every gate expands alike)
# ---------------------------------------------------------------------------


def expand_home(path: str) -> str:
    r"""Expand a bare leading ``~`` (``~``, ``~/...``) to the user's home; return every other spelling unchanged.

    ``os.path.expanduser`` also reads ``~name`` as another user's home, and on Windows turns the Office lock file
    ``~$report.docx`` into ``C:\Users\$report.docx``; such names are ordinary files of a workspace. Only the bare
    tilde is a home spelling that the file tools and the permission engine read the same way.
    """
    if path == "~" or path.startswith(("~/", "~\\")):
        return os.path.expanduser(path)
    return path


# ---------------------------------------------------------------------------
# Path boundary and safe join checks
# ---------------------------------------------------------------------------


def is_within_boundary(target: str | Path, boundary: str | Path) -> bool:
    """严格检查目标路径是否处于边界目录内。

    基于真实物理路径（resolve）进行校验，防御符号链接逃逸，
    并使用现代的 is_relative_to() 替代脆弱的字符串前缀匹配。
    """
    try:
        t = Path(target).resolve()
        b = Path(boundary).resolve()
        return t.is_relative_to(b)
    except Exception:
        return False


def safe_join_path(base_dir: str | Path, user_input: str | Path) -> Path:
    """安全地拼接并解析路径，防御所有已知路径攻击，同时保持虚拟路径兼容性。

    防御向量：
    1. 空字节注入 (Null Byte Injection)
    2. 绝对路径替换攻击
    3. 目录遍历 (Directory Traversal, ../)
    4. 符号链接逃逸 (Symlink attacks)

    架构亮点：
    - 验证环节使用真实的物理路径（resolve()）确保无逃逸风险。
    - 最终返回规范化后的虚拟（未 resolve）绝对路径，
      确保 Docker 挂载卷、软链接工作区等外部系统依赖的路径前缀不变，杜绝兼容性 Bug。

    Args:
        base_dir: 基础安全边界目录
        user_input: 用户输入的相对路径

    Returns:
        拼接并规范化后的虚拟绝对路径 (Path)

    Raises:
        ValueError: 如果检测到任何路径攻击、解析失败或传入文本内容而非路径
    """
    input_str = str(user_input)
    if "\0" in input_str:
        raise ValueError("Null byte injection detected in path")
    if is_content_not_path(input_str):
        raise ValueError("Invalid path: content or multiline string cannot be parsed as a filesystem path")

    user_path = Path(user_input)
    if user_path.is_absolute():
        raise ValueError(f"Absolute paths are not allowed: {user_input}")

    # 获取虚拟绝对基路径（不展开符号链接）
    base_path_obj = Path(base_dir).absolute()

    # 获取虚拟绝对最终路径
    final_virtual_path = Path(os.path.normpath(base_path_obj / user_path))

    try:
        # 进行安全的物理边界校验
        resolved_final = final_virtual_path.resolve()
        resolved_base = base_path_obj.resolve()
    except Exception as e:
        raise ValueError(f"Path resolution failed: {e}") from e

    if not resolved_final.is_relative_to(resolved_base):
        raise ValueError(f"Path traversal detected: {user_input} resolves outside base directory")

    return final_virtual_path


# ---------------------------------------------------------------------------
# Check functions
# ---------------------------------------------------------------------------


def is_dangerous_path(path: str) -> bool:
    """Check if *path* falls under any dangerous root.

    The path and each root are resolved once and compared as canonical text, a whole segment at a time, so a
    partial-name sibling such as ``/etcetera`` is no match. The roots are resolved on every call and not kept: a root
    that became a link after import must be followed to the place it now leads. Both sides are read in the
    ``deny_form`` spelling, so ``~/.SSH`` is ``~/.ssh`` where the volume ignores case.
    """
    if not path or not path.strip() or is_oversized_path(path):
        return False
    try:
        normalised = deny_form(os.path.realpath(os.path.expanduser(path)))
        return any(is_canonical_subpath(normalised, deny_form(os.path.realpath(root))) for root in DANGEROUS_PATHS)
    except Exception:
        return False


def covers_dangerous_path(path: str) -> bool:
    """Check if *path* is, or is an ancestor of, any dangerous root.

    The counterpart of ``is_dangerous_path``: that check refuses a path *inside* a dangerous root,
    this one refuses a path that *contains* one. A grant of write access to a home directory, a
    drive root or ``/`` reaches ``~/.ssh`` and ``/etc`` through the tree even though none of them
    is the path itself.
    """
    if not path or not path.strip() or is_oversized_path(path):
        return False
    try:
        root = Path(deny_form(os.path.realpath(os.path.expanduser(path))))
        return any(Path(deny_form(dp)).is_relative_to(root) for dp in DANGEROUS_PATHS)
    except (OSError, ValueError):
        return False


def is_special_file(path: str, *, follow_symlinks: bool = False) -> bool:
    """Whether *path* is a character or block device, a FIFO or a socket that exists on disk.

    ``lstat`` by default, so a link to such a file is the link; with ``follow_symlinks`` the link is followed, which
    is how a spelling that crosses a link before a ``..`` (``lnk/../pipe``) reaches the file. Text no file can be named
    by is no special file.
    """
    try:
        mode = (os.stat if follow_symlinks else os.lstat)(path).st_mode
    except (OSError, ValueError):
        return False
    return stat.S_ISCHR(mode) or stat.S_ISBLK(mode) or stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)


def is_blocked_device_path(path: str) -> bool:
    """Check if *path* refers to a blocked character/block/special device, a Windows device or a network share.

    Performs pre-IO static inspection of path patterns (network-share and NT-namespace
    spellings, Windows device names on Windows, absolute POSIX special filesystems) as
    well as filesystem stat mode checks and a realpath check when the path exists.
    Relative names such as ``dev/notes.txt`` or ``docs/aux.md`` are ordinary files and
    pass. Immune to trailing spaces, slashes, or alternate casings.
    """
    if not path or not path.strip() or is_oversized_path(path):
        return False

    cleaned = path.strip()
    norm_slash = cleaned.replace("\\", "/")

    # 1. Network-share and NT-namespace spellings, and the forward-slash device namespaces (//./, //?/)
    if is_network_or_nt_path(cleaned) or cleaned.startswith(_DEVICE_NAMESPACE_FORWARD_PREFIXES):
        return True

    # 2. Absolute POSIX special filesystems (/dev, /proc, /sys)
    if (
        norm_slash.startswith(_POSIX_SPECIAL_FILESYSTEM_PREFIXES)
        or norm_slash.rstrip("/") in _POSIX_SPECIAL_FILESYSTEM_ROOTS
    ):
        return True

    # 3. Windows reserved device names with or without extensions; Windows drops the spaces before the extension,
    #    so ``NUL .txt`` is the NUL device. What follows a colon is not part of the name: ``CON:`` and ``NUL:stream``
    #    are refused like ``CON`` and ``NUL``, while a drive letter (``C:``) is no device name.
    if _IS_WINDOWS:
        for seg in norm_slash.split("/"):
            if seg and seg.partition(":")[0].split(".")[0].rstrip(" ").upper() in BLOCKED_DEVICE_NAMES:
                return True

    try:
        expanded = os.path.expanduser(cleaned)
    except (OSError, ValueError):
        # No file is named by such text (a NUL byte, a lone surrogate), so it is none of the files checked below.
        return False

    # 4. OS filesystem stat mode verification (if path exists on disk, check non-regular special file types)
    if is_special_file(expanded):
        return True

    # 5. The canonical path against the special filesystem roots; the roots are resolved on every call because one
    #    may have become a link since import, and both sides are canonical, so the test compares text.
    try:
        real_p = os.path.realpath(expanded)
        return any(is_canonical_subpath(real_p, os.path.realpath(root)) for root in _POSIX_SPECIAL_FILESYSTEM_ROOTS)
    except (OSError, ValueError):
        return False
