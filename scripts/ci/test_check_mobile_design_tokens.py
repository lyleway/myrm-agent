#!/usr/bin/env python3
"""Unit tests for check_mobile_design_tokens.py and shared mobile UI gates.

[INPUT]
- Temporary fixture JSON, CSS, Swift, Kotlin and localization files

[OUTPUT]
- Verifies passing, drift, missing-key, emoji, ToC-term, allowlist and i18n parity paths

[POS]
Self-test suite for `scripts/ci/check_mobile_design_tokens.py` (R1 & R6).
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_mobile_design_tokens as gate  # noqa: E402


class DesignTokensGateTests(unittest.TestCase):
    def test_real_repo_tokens_match_css(self) -> None:
        self.assertEqual(gate.validate_design_tokens(), [])

    def test_single_color_drift_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tokens_copy = Path(tmp) / "design_tokens.json"
            data = json.loads(gate.TOKENS_PATH.read_text(encoding="utf-8"))
            data["colors"]["light"]["primary"] = "#123456"
            tokens_copy.write_text(json.dumps(data), encoding="utf-8")
            violations = gate.validate_design_tokens(tokens_path=tokens_copy)
            self.assertTrue(any("colors.light.primary" in v for v in violations), violations)

    def test_missing_key_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tokens_copy = Path(tmp) / "design_tokens.json"
            data = json.loads(gate.TOKENS_PATH.read_text(encoding="utf-8"))
            del data["colors"]["dark"]["warning"]
            tokens_copy.write_text(json.dumps(data), encoding="utf-8")
            violations = gate.validate_design_tokens(tokens_path=tokens_copy)
            self.assertTrue(any("missing colors.dark.warning" in v for v in violations), violations)

    def test_toc_purity_blocks_terms_and_emoji_but_respects_allowlist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            primary = root / "ChatCanvas.kt"
            primary.write_text(
                '// E2EE comment ignored\nval a = "Send over E2EE"\nval b = "Hi \U0001f680"\n',
                encoding="utf-8",
            )
            diag = root / "DiagnosticsScreen.kt"
            diag.write_text('val info = "Keystore E2EE HTTP 401"\n', encoding="utf-8")
            violations = gate.scan_toc_purity([primary, diag], {"DiagnosticsScreen.kt"}, root)
            self.assertTrue(any("E2EE" in v for v in violations), violations)
            self.assertTrue(any("emoji" in v for v in violations), violations)
            self.assertFalse(any("DiagnosticsScreen.kt" in v for v in violations), violations)

    def test_bilingual_missing_key_fails_and_parity_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ios_bad = Path(tmp) / "L10n.swift"
            ios_bad.write_text(
                'static let zh: [String: String] = [\n  "app.title": "我的",\n  "app.only_zh": "仅中文",\n]\n'
                'static let en: [String: String] = [\n  "app.title": "Mine",\n]\n',
                encoding="utf-8",
            )
            bad_violations = gate.validate_bilingual_keys(ios_bad, "ios")
            self.assertTrue(any("app.only_zh" in v for v in bad_violations), bad_violations)

            android_ok = Path(tmp) / "Strings.kt"
            android_ok.write_text(
                'val zh: Map<String, String> = mapOf(\n  "app.title" to "我的",\n)\n'
                'val en: Map<String, String> = mapOf(\n  "app.title" to "Mine",\n)\n',
                encoding="utf-8",
            )
            self.assertEqual(gate.validate_bilingual_keys(android_ok, "android"), [])

    def test_native_theme_validation_detects_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data = json.loads(gate.TOKENS_PATH.read_text(encoding="utf-8"))
            def fmt_kotlin(palette: dict[str, str]) -> str:
                lines = []
                for k, v in palette.items():
                    r, g, b, a = gate.normalize_hex(v)
                    lines.append(f"val {k[0].upper() + k[1:]} = Color(0x{a:02X}{r:02X}{g:02X}{b:02X})")
                return "\n".join(lines)

            kt = Path(tmp) / "MyrmTheme.kt"
            kt.write_text(
                f"// TOKEN_PALETTE_LIGHT_BEGIN\n{fmt_kotlin(data['colors']['light'])}\n// TOKEN_PALETTE_LIGHT_END\n"
                f"// TOKEN_PALETTE_DARK_BEGIN\n{fmt_kotlin(data['colors']['dark'])}\n// TOKEN_PALETTE_DARK_END\n"
                f"// TOKEN_GRADIENT_BEGIN\n{fmt_kotlin(data['brandGradient'])}\n// TOKEN_GRADIENT_END\n",
                encoding="utf-8",
            )
            self.assertEqual(gate.validate_mobile_theme_file(gate.TOKENS_PATH, kt, "android"), [])
            drifted = kt.read_text(encoding="utf-8").replace("0xFF6799A0", "0xFF112233", 1)
            kt.write_text(drifted, encoding="utf-8")
            violations = gate.validate_mobile_theme_file(gate.TOKENS_PATH, kt, "android")
            self.assertTrue(any("light.primary" in v for v in violations), violations)


if __name__ == "__main__":
    unittest.main()
