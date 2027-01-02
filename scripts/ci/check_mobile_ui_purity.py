#!/usr/bin/env python3
"""ToC UI purity and zh/en localization parity gate shared by iOS and Android CI.

[INPUT]
- Mobile primary UI source files, secondary diagnostics allowlist and `L10n.swift` / `Strings.kt`

[OUTPUT]
- List of violations when primary UI leaks native emoji or internal engineering terms,
  or when zh/en localization key sets diverge.

[POS]
Shared static UI quality module imported by `myrm-mobile-ios/scripts/check_docs.py`
and `myrm-mobile-android/scripts/check_structure.py`.
"""

from __future__ import annotations

import re
from pathlib import Path

MAX_SHARED_GATE_LINES = 400

# Forbidden internal engineering terms in primary ToC UI and user-facing strings.
FORBIDDEN_TOC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("E2EE", re.compile(r"\bE2EE\b", re.IGNORECASE)),
    ("Keychain", re.compile(r"\bKeychain\b", re.IGNORECASE)),
    ("Keystore", re.compile(r"\bKeystore\b", re.IGNORECASE)),
    ("shared core", re.compile(r"\bshared\s+core\b", re.IGNORECASE)),
    ("Sanitized URL", re.compile(r"Sanitized\s+URL", re.IGNORECASE)),
    ("Chat id", re.compile(r"\bChat\s+id\b", re.IGNORECASE)),
    ("Agent id", re.compile(r"\bAgent\s+id\b", re.IGNORECASE)),
    ("Project id", re.compile(r"\bProject\s+id\b", re.IGNORECASE)),
    ("generation", re.compile(r"\bgeneration\b", re.IGNORECASE)),
    ("HTTP 4xx", re.compile(r"\bHTTP\s*4\d{0,2}")),
    ("HTTP 5xx", re.compile(r"\bHTTP\s*5\d{0,2}")),
    ("Attach stream", re.compile(r"Attach\s+stream", re.IGNORECASE)),
    ("#e2ee=", re.compile(r"#e2ee=", re.IGNORECASE)),
    ("SHA-512", re.compile(r"\bSHA-512\b", re.IGNORECASE)),
)

# Common native emoji / pictograph Unicode blocks (excludes geometric arrows / ASCII).
EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F5FF"
    "\U0001F600-\U0001F64F"
    "\U0001F680-\U0001F6FF"
    "\U0001F700-\U0001F77F"
    "\U0001F780-\U0001F7FF"
    "\U0001F800-\U0001F8FF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\U00002600-\U000026FF"
    "\U00002700-\U000027BF"
    "\U00002B50"
    "]"
)


def _strip_comments_for_scan(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.DOTALL)
    out_lines: list[str] = []
    for line in text.splitlines():
        if line.lstrip().startswith("//"):
            out_lines.append("")
            continue
        idx = line.find(" //")
        out_lines.append(line[:idx] if idx >= 0 else line)
    return "\n".join(out_lines)


def _extract_quoted_literals(line: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r'"((?:\\.|[^"\\])*)"', line)]


def scan_toc_purity(files: list[Path], allowlist_names: set[str], root: Path) -> list[str]:
    """Scan primary UI and localization string literals for emoji and forbidden tech terms."""
    violations: list[str] = []
    for path in files:
        if path.name in allowlist_names:
            continue
        rel = path.relative_to(root)
        cleaned = _strip_comments_for_scan(path.read_text(encoding="utf-8"))
        for lineno, line in enumerate(cleaned.splitlines(), start=1):
            for literal in _extract_quoted_literals(line):
                emoji_match = EMOJI_RE.search(literal)
                if emoji_match:
                    violations.append(f"{rel}:{lineno} native emoji {emoji_match.group(0)!r} in primary UI")
                for label, pattern in FORBIDDEN_TOC_PATTERNS:
                    if pattern.search(literal):
                        violations.append(f"{rel}:{lineno} forbidden ToC term {label!r} in {literal!r}")
    return violations


def extract_i18n_keys(text: str, platform: str) -> tuple[set[str], set[str]]:
    """Extract (zh_keys, en_keys) from Swift L10n or Kotlin Strings source."""
    if platform == "ios":
        zh_block = re.search(r"static\s+let\s+zh\s*:\s*\[String\s*:\s*String\]\s*=\s*\[(.*?)\n\s*\]", text, re.DOTALL)
        en_block = re.search(r"static\s+let\s+en\s*:\s*\[String\s*:\s*String\]\s*=\s*\[(.*?)\n\s*\]", text, re.DOTALL)
        key_re = re.compile(r'^\s*"([a-z0-9_.]+)"\s*:', re.MULTILINE)
    else:
        zh_block = re.search(r"val\s+zh\s*:\s*Map<String,\s*String>\s*=\s*mapOf\((.*?)\n\s*\)", text, re.DOTALL)
        en_block = re.search(r"val\s+en\s*:\s*Map<String,\s*String>\s*=\s*mapOf\((.*?)\n\s*\)", text, re.DOTALL)
        key_re = re.compile(r'^\s*"([a-z0-9_.]+)"\s+to\s+"', re.MULTILINE)
    zh_keys = set(key_re.findall(zh_block.group(1))) if zh_block else set()
    en_keys = set(key_re.findall(en_block.group(1))) if en_block else set()
    return zh_keys, en_keys


def validate_bilingual_keys(i18n_path: Path, platform: str) -> list[str]:
    if not i18n_path.is_file():
        return [f"missing {platform} localization file: {i18n_path}"]
    zh_keys, en_keys = extract_i18n_keys(i18n_path.read_text(encoding="utf-8"), platform)
    if not zh_keys or not en_keys:
        return [f"{i18n_path.name} missing zh or en key map (zh={len(zh_keys)}, en={len(en_keys)})"]
    violations: list[str] = []
    missing_in_en = sorted(zh_keys - en_keys)
    missing_in_zh = sorted(en_keys - zh_keys)
    if missing_in_en:
        violations.append(f"{i18n_path.name} keys missing in en: {missing_in_en}")
    if missing_in_zh:
        violations.append(f"{i18n_path.name} keys missing in zh: {missing_in_zh}")
    return violations


def check_shared_gate_ceiling(repo_root: Path) -> list[str]:
    violations: list[str] = []
    for rel in (
        "scripts/ci/check_mobile_design_tokens.py",
        "scripts/ci/check_mobile_ui_purity.py",
        "scripts/ci/test_check_mobile_design_tokens.py",
    ):
        path = repo_root / rel
        if path.is_file():
            count = len(path.read_text(encoding="utf-8").splitlines())
            if count > MAX_SHARED_GATE_LINES:
                violations.append(f"{rel} has {count} lines (> {MAX_SHARED_GATE_LINES})")
    return violations
