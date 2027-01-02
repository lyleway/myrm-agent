#!/usr/bin/env python3
"""Fractal documentation and source-shape gate for myrm-mobile-ios.

[INPUT]
- myrm-mobile-ios directory tree, `_ARCH.md` files, `.swift`/`.sh`/`.py` sources

[OUTPUT]
- Exit code 0 when every directory has `_ARCH.md`, every source has a `[POS]` header and no checked file exceeds 400 lines

[POS]
CI/local quality gate invoked by `.github/workflows/mobile-ios-ci.yml`; keeps the Swift package and App fractal-documented.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIR_NAMES = {
    ".git",
    ".build",
    ".swiftpm",
    "build",
    "DerivedData",
    "__pycache__",
}
SOURCE_SUFFIXES = {".swift", ".sh", ".py"}
MAX_LINES = 400
HEADER_SCAN_LINES = 50
GENERATED_PARTS = {"Generated"}


def collect_dirs(root: Path) -> list[Path]:
    result = [root]
    for path in sorted(root.rglob("*")):
        if not path.is_dir():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in SKIP_DIR_NAMES or part.endswith(".xcodeproj") for part in rel_parts):
            continue
        result.append(path)
    return result


def collect_sources(root: Path) -> list[Path]:
    result: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix not in SOURCE_SUFFIXES:
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in SKIP_DIR_NAMES or part.endswith(".xcodeproj") for part in rel_parts):
            continue
        if path.suffix == ".swift" and any(part in GENERATED_PARTS for part in rel_parts):
            continue
        result.append(path)
    return result


def main() -> int:
    violations: list[str] = []
    directories = collect_dirs(ROOT)
    if not (ROOT / "_ARCH.md").is_file():
        violations.append("missing root _ARCH.md")

    for directory in directories:
        arch = directory / "_ARCH.md"
        relative = directory.relative_to(ROOT) or Path(".")
        if not arch.is_file():
            violations.append(f"missing _ARCH.md in {relative}")
            continue
        content = arch.read_text(encoding="utf-8")
        if "[POS]" not in content:
            violations.append(f"{arch.relative_to(ROOT)} lacks [POS] marker")
        if relative != Path(".") and "父模块" not in content:
            violations.append(f"{arch.relative_to(ROOT)} lacks 父模块 link")

    sources = collect_sources(ROOT)
    for source in sources:
        relative = source.relative_to(ROOT)
        lines = source.read_text(encoding="utf-8").splitlines()
        if len(lines) > MAX_LINES:
            violations.append(f"{relative} has {len(lines)} lines (> {MAX_LINES})")
        head = "\n".join(lines[:HEADER_SCAN_LINES])
        if "[POS]" not in head:
            violations.append(f"{relative} lacks [POS] header in first {HEADER_SCAN_LINES} lines")

    if violations:
        print("myrm-mobile-ios docs/source gate failed:", file=sys.stderr)
        for violation in violations:
            print(f"  - {violation}", file=sys.stderr)
        return 1

    max_measured = max(
        (len(path.read_text(encoding="utf-8").splitlines()) for path in sources),
        default=0,
    )
    print(
        f"OK: {len(directories)} fractal docs, {len(sources)} sources <= {MAX_LINES} lines "
        f"(max {max_measured})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
