#!/usr/bin/env python3
"""Structure, design-token, ToC-purity and i18n parity gate for myrm-mobile-android.

[INPUT]
- `myrm-mobile-android` source tree, `_ARCH.md` files and `app/build.gradle.kts`
- Shared validator `scripts/ci/check_mobile_design_tokens.py` & `shared/config/design_tokens.json`

[OUTPUT]
- Exit code 0 when fractal docs, 400-line ceiling, no tracked artifacts, zero
  `material-icons-extended`, design tokens, ToC purity and bilingual parity all pass.

[POS]
CI/local quality gate invoked by `.github/workflows/mobile-android-ci.yml`.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT.parent
sys.path.insert(0, str(REPO_ROOT / "scripts/ci"))
import check_mobile_design_tokens as token_gate  # noqa: E402
import check_mobile_ui_purity as purity_gate  # noqa: E402

THEME_PATH = ROOT / "app/src/main/kotlin/com/myrmagent/mobile/ui/theme/MyrmTheme.kt"
STRINGS_PATH = ROOT / "app/src/main/kotlin/com/myrmagent/mobile/ui/i18n/Strings.kt"
UI_ROOT = ROOT / "app/src/main/kotlin/com/myrmagent/mobile/ui"
ALLOWLIST_NAMES = {"DiagnosticsScreen.kt"}


def check_structure(root: pathlib.Path = ROOT) -> tuple[list[str], int]:
    violations: list[str] = []
    package_roots = [
        root / "app/src/main/kotlin/com/myrmagent/mobile",
        root / "app/src/test/kotlin/com/myrmagent/mobile",
    ]
    required = [
        root,
        root / "scripts",
        root / "app",
        root / "app/src/main",
        root / "app/src/test",
        *package_roots,
    ]
    for base in package_roots:
        for directory in base.rglob("*"):
            if directory.is_dir() and any(p.suffix == ".kt" for p in directory.iterdir() if p.is_file()):
                required.append(directory)
    missing = [str(directory.relative_to(root)) for directory in required if not (directory / "_ARCH.md").is_file()]
    if missing:
        violations.append(f"missing _ARCH.md: {missing}")

    checked_suffixes = {".kt", ".kts", ".sh", ".xml", ".md", ".gradle", ".py"}
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if path.name not in {"gradlew", "gradlew.bat"} and path.suffix not in checked_suffixes:
            continue
        if "build" in path.parts or ".gradle" in path.parts:
            continue
        lines = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
        if lines > 400:
            violations.append(f"file over 400 lines: {path.relative_to(root)} ({lines})")

    tracked = subprocess.check_output(["git", "ls-files", "--full-name"], cwd=REPO_ROOT, text=True).splitlines()
    forbidden = [
        path
        for path in tracked
        if path.startswith("myrm-mobile-android/")
        and (
            path.endswith((".apk", ".so", ".a", ".dylib", "myrm_mobile_core.kt"))
            or "/build/" in path
            or path.startswith("myrm-mobile-android/app/src/main/jniLibs/")
        )
    ]
    if forbidden:
        violations.append(f"generated artifacts must not be tracked: {forbidden}")

    gradle = (root / "app/build.gradle.kts").read_text(encoding="utf-8")
    if 'applicationId = "com.myrmagent.mobile"' not in gradle:
        violations.append("applicationId must be com.myrmagent.mobile")
    if "material-icons-extended" in gradle:
        violations.append("forbidden heavy dependency material-icons-extended in app/build.gradle.kts")

    manifest = (root / "app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    if 'android:windowSoftInputMode="adjustResize"' not in manifest:
        violations.append("AndroidManifest.xml missing adjustResize soft input mode")
    return violations, len(required)


def check_ui_gates() -> list[str]:
    violations: list[str] = []
    violations.extend(token_gate.validate_design_tokens())
    violations.extend(token_gate.validate_mobile_theme_file(token_gate.TOKENS_PATH, THEME_PATH, "android"))
    violations.extend(purity_gate.validate_bilingual_keys(STRINGS_PATH, "android"))
    violations.extend(purity_gate.check_shared_gate_ceiling(REPO_ROOT))
    ui_files = sorted(p for p in UI_ROOT.rglob("*.kt") if p.is_file())
    violations.extend(purity_gate.scan_toc_purity(ui_files, ALLOWLIST_NAMES, ROOT))
    return violations


def main() -> int:
    violations, doc_count = check_structure(ROOT)
    violations.extend(check_ui_gates())
    if violations:
        print("myrm-mobile-android gate failed:", file=sys.stderr)
        for item in violations:
            print(f"  - {item}", file=sys.stderr)
        return 1
    print(
        f"OK: {doc_count} fractal docs, <=400 lines, tokens matched, ToC clean, zh/en parity verified"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
