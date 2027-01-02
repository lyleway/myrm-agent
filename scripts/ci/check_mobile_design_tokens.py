#!/usr/bin/env python3
"""Cross-platform mobile design-token, ToC-purity and i18n parity gate.

[INPUT]
- `shared/config/design_tokens.json`
- `myrm-agent-frontend/src/app/theme-variables.css` & `tailwind-theme.css`
- Optional Swift/Kotlin theme, UI source and localization files

[OUTPUT]
- Exit code 0 when design tokens match Web CSS, native theme constants match tokens,
  primary UI contains zero native emoji / forbidden engineering terms, and zh/en keys match 1:1.

[POS]
Shared CI gate module invoked directly for R1 token checks and imported by
`myrm-mobile-ios/scripts/check_docs.py` and `myrm-mobile-android/scripts/check_structure.py`.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOKENS_PATH = REPO_ROOT / "shared/config/design_tokens.json"
THEME_CSS_PATH = REPO_ROOT / "myrm-agent-frontend/src/app/theme-variables.css"
TAILWIND_CSS_PATH = REPO_ROOT / "myrm-agent-frontend/src/app/tailwind-theme.css"

CSS_DIRECT_MAP: dict[str, str] = {
    "background": "--background",
    "foreground": "--foreground",
    "card": "--card",
    "popover": "--popover",
    "secondary": "--secondary",
    "muted": "--muted",
    "mutedForeground": "--muted-foreground",
    "border": "--border",
    "input": "--input",
    "primary": "--primary",
    "primaryForeground": "--primary-foreground",
    "primaryHover": "--primary-hover",
    "primaryDark": "--primary-dark",
    "accentWarm": "--accent-warm",
    "accentWarmForeground": "--accent-warm-foreground",
    "buttonFillHover": "--button-fill-hover",
    "destructive": "--destructive",
    "destructiveForeground": "--destructive-foreground",
    "destructiveText": "--destructive-text",
    "warning": "--warning",
    "warningForeground": "--warning-foreground",
}
REQUIRED_DERIVED_TOKENS: tuple[str, ...] = ("codeBg", "codeBorder")
REQUIRED_COLOR_KEYS: tuple[str, ...] = tuple(CSS_DIRECT_MAP) + REQUIRED_DERIVED_TOKENS
REQUIRED_TAILWIND_VARS: tuple[str, ...] = (
    "--color-background",
    "--color-foreground",
    "--color-card",
    "--color-popover",
    "--color-secondary",
    "--color-muted",
    "--color-muted-foreground",
    "--color-border",
    "--color-input",
    "--color-primary",
    "--color-primary-foreground",
    "--color-primary-hover",
    "--color-primary-dark",
    "--color-accent-warm",
    "--color-accent-warm-foreground",
    "--color-destructive",
    "--color-destructive-foreground",
    "--color-destructive-text",
    "--color-warning",
    "--color-warning-foreground",
    "--radius-lg",
)
EXPECTED_RADII: dict[str, int] = {"sm": 8, "md": 12, "lg": 16, "xl": 24}

HEX_RE = re.compile(r"^#([0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
CSS_DECL_RE = re.compile(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", re.IGNORECASE)
CSS_MIX_RE = re.compile(
    r"^color-mix\(\s*in\s+srgb\s*,\s*([^,]+?)\s+([0-9.]+)%\s*,\s*([^,]+?)(?:\s+([0-9.]+)%)?\s*\)$",
    re.IGNORECASE,
)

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

SWIFT_COLOR_RE = re.compile(
    r"static\s+let\s+([a-zA-Z0-9_]+)\s*=\s*Color\(\s*argb:\s*0x([0-9a-fA-F]{8})\s*\)"
)
KOTLIN_COLOR_RE = re.compile(
    r"val\s+([a-zA-Z0-9_]+)\s*=\s*Color\(\s*0x([0-9a-fA-F]{8})\s*\)"
)


def _strip_css_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)


def _extract_css_block(css: str, selector: str) -> dict[str, str]:
    clean = _strip_css_comments(css)
    pattern = re.compile(rf"{re.escape(selector)}\s*\{{", re.MULTILINE)
    match = pattern.search(clean)
    if match is None:
        raise ValueError(f"missing CSS block for selector {selector!r}")
    start = match.end()
    depth = 1
    idx = start
    while idx < len(clean) and depth > 0:
        if clean[idx] == "{":
            depth += 1
        elif clean[idx] == "}":
            depth -= 1
        idx += 1
    if depth != 0:
        raise ValueError(f"unclosed CSS block for selector {selector!r}")
    body = clean[start : idx - 1]
    return {name.lower(): " ".join(value.split()) for name, value in CSS_DECL_RE.findall(body)}


def normalize_hex(value: str) -> tuple[int, int, int, int]:
    match = HEX_RE.match(value.strip())
    if match is None:
        raise ValueError(f"invalid hex color: {value!r}")
    digits = match.group(1)
    r = int(digits[0:2], 16)
    g = int(digits[2:4], 16)
    b = int(digits[4:6], 16)
    a = int(digits[6:8], 16) if len(digits) == 8 else 255
    return (r, g, b, a)


def rgba_to_hex(rgba: tuple[int, int, int, int]) -> str:
    r, g, b, a = rgba
    if a == 255:
        return f"#{r:02x}{g:02x}{b:02x}"
    return f"#{r:02x}{g:02x}{b:02x}{a:02x}"


def argb_int_to_hex(argb: str) -> str:
    a = int(argb[0:2], 16)
    r = int(argb[2:4], 16)
    g = int(argb[4:6], 16)
    b = int(argb[6:8], 16)
    return rgba_to_hex((r, g, b, a))


def _resolve_css_color(expr: str, vars_map: dict[str, str], depth: int = 0) -> tuple[tuple[int, int, int, int], bool]:
    if depth > 8:
        raise ValueError(f"cyclic CSS var reference: {expr!r}")
    clean = expr.strip()
    if clean.lower() == "transparent":
        return (0, 0, 0, 0), False
    if HEX_RE.match(clean):
        return normalize_hex(clean), False
    var_match = re.fullmatch(r"var\(\s*(--[a-z0-9-]+)\s*\)", clean, flags=re.IGNORECASE)
    if var_match:
        ref = var_match.group(1).lower()
        if ref not in vars_map:
            raise ValueError(f"undefined CSS var {ref!r}")
        return _resolve_css_color(vars_map[ref], vars_map, depth + 1)
    mix_match = CSS_MIX_RE.match(clean)
    if mix_match:
        c1, _ = _resolve_css_color(mix_match.group(1), vars_map, depth + 1)
        w1 = float(mix_match.group(2)) / 100.0
        c2, _ = _resolve_css_color(mix_match.group(3), vars_map, depth + 1)
        w2 = float(mix_match.group(4)) / 100.0 if mix_match.group(4) is not None else max(0.0, 1.0 - w1)
        if c2[3] == 0:
            return (c1[0], c1[1], c1[2], round(c1[3] * w1)), True
        if c1[3] == 0:
            return (c2[0], c2[1], c2[2], round(c2[3] * w2)), True
        return tuple(round(a * w1 + b * w2) for a, b in zip(c1, c2)), True  # type: ignore[return-value]
    raise ValueError(f"unsupported CSS color expression: {expr!r}")


def _extract_gradient_endpoints(expr: str) -> tuple[str, str] | None:
    hexes = re.findall(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", expr)
    if len(hexes) < 2:
        return None
    return rgba_to_hex(normalize_hex(hexes[0])), rgba_to_hex(normalize_hex(hexes[-1]))


def validate_design_tokens(
    tokens_path: Path = TOKENS_PATH,
    theme_css_path: Path = THEME_CSS_PATH,
    tailwind_css_path: Path = TAILWIND_CSS_PATH,
) -> list[str]:
    """Validate `design_tokens.json` against Web CSS variables and radii."""
    violations: list[str] = []
    if not tokens_path.is_file():
        return [f"missing design tokens file: {tokens_path}"]
    try:
        data = json.loads(tokens_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"invalid JSON in {tokens_path}: {exc}"]

    if not isinstance(data, dict):
        return ["design_tokens.json root must be a JSON object"]

    theme_css = theme_css_path.read_text(encoding="utf-8")
    tailwind_css = _strip_css_comments(tailwind_css_path.read_text(encoding="utf-8"))
    light_css = _extract_css_block(theme_css, ":root")
    dark_css = {**light_css, **_extract_css_block(theme_css, ".dark")}

    colors = data.get("colors")
    if not isinstance(colors, dict):
        return ["design_tokens.json missing 'colors' object"]

    for mode, css_vars in (("light", light_css), ("dark", dark_css)):
        palette = colors.get(mode)
        if not isinstance(palette, dict):
            violations.append(f"design_tokens.json missing colors.{mode}")
            continue
        for key in REQUIRED_COLOR_KEYS:
            if key not in palette:
                violations.append(f"missing colors.{mode}.{key}")
                continue
            token_val = palette[key]
            if not isinstance(token_val, str) or not HEX_RE.match(token_val):
                violations.append(f"invalid hex for colors.{mode}.{key}: {token_val!r}")
                continue
            css_name = CSS_DIRECT_MAP.get(key)
            if css_name is None:
                continue
            if css_name not in css_vars:
                violations.append(f"missing CSS variable {css_name} in {mode}")
                continue
            expected_rgba, is_mixed = _resolve_css_color(css_vars[css_name], css_vars)
            actual_rgba = normalize_hex(token_val)
            tolerance = 1 if is_mixed else 0
            if any(abs(a - e) > tolerance for a, e in zip(actual_rgba, expected_rgba)):
                violations.append(
                    f"drift colors.{mode}.{key}: token={token_val} css({css_name})={rgba_to_hex(expected_rgba)}"
                )
        if palette.get("codeBorder") != palette.get("border"):
            violations.append(
                f"drift colors.{mode}.codeBorder ({palette.get('codeBorder')}) != border ({palette.get('border')})"
            )

    gradient = data.get("brandGradient")
    logo_expr = light_css.get("--brand-logo-gradient", "")
    endpoints = _extract_gradient_endpoints(logo_expr)
    if not isinstance(gradient, dict) or endpoints is None:
        violations.append("missing brandGradient or --brand-logo-gradient endpoints")
    else:
        for field, expected in (("start", endpoints[0]), ("end", endpoints[1])):
            val = gradient.get(field)
            if not isinstance(val, str) or not HEX_RE.match(val):
                violations.append(f"invalid brandGradient.{field}: {val!r}")
            elif rgba_to_hex(normalize_hex(val)) != expected:
                violations.append(f"drift brandGradient.{field}: token={val} css={expected}")

    radii = data.get("radii")
    if radii != EXPECTED_RADII:
        violations.append(f"drift radii: token={radii!r} expected={EXPECTED_RADII!r}")
    radius_css = light_css.get("--radius", "")
    if radius_css != "0.5rem":
        violations.append(f"CSS --radius changed from 0.5rem to {radius_css!r}")

    for var_name in REQUIRED_TAILWIND_VARS:
        if f"{var_name}:" not in tailwind_css:
            violations.append(f"tailwind-theme.css missing {var_name}")
    return violations


def _extract_native_palette_blocks(text: str, platform: str) -> dict[str, dict[str, str]]:
    modes: dict[str, dict[str, str]] = {"light": {}, "dark": {}, "gradient": {}}
    marker_patterns = {
        "light": re.compile(r"TOKEN_PALETTE_LIGHT_BEGIN(.*?)TOKEN_PALETTE_LIGHT_END", re.DOTALL),
        "dark": re.compile(r"TOKEN_PALETTE_DARK_BEGIN(.*?)TOKEN_PALETTE_DARK_END", re.DOTALL),
        "gradient": re.compile(r"TOKEN_GRADIENT_BEGIN(.*?)TOKEN_GRADIENT_END", re.DOTALL),
    }
    color_re = SWIFT_COLOR_RE if platform == "ios" else KOTLIN_COLOR_RE
    for key, pattern in marker_patterns.items():
        match = pattern.search(text)
        if match is None:
            continue
        for name, argb in color_re.findall(match.group(1)):
            lower_name = name[0].lower() + name[1:]
            modes[key][lower_name] = argb_int_to_hex(argb)
    return modes


def validate_mobile_theme_file(tokens_path: Path, theme_path: Path, platform: str) -> list[str]:
    """Ensure Swift/Kotlin MyrmTheme constants match `design_tokens.json` byte-for-byte."""
    if not theme_path.is_file():
        return [f"missing {platform} theme file: {theme_path}"]
    data = json.loads(tokens_path.read_text(encoding="utf-8"))
    blocks = _extract_native_palette_blocks(theme_path.read_text(encoding="utf-8"), platform)
    violations: list[str] = []
    for mode in ("light", "dark"):
        expected: dict[str, str] = data["colors"][mode]
        actual = blocks[mode]
        if not actual:
            violations.append(f"{theme_path.name} missing TOKEN_PALETTE_{mode.upper()} markers or colors")
            continue
        for key, hex_val in expected.items():
            expected_norm = rgba_to_hex(normalize_hex(hex_val))
            if key not in actual:
                violations.append(f"{theme_path.name} missing {mode}.{key}")
            elif actual[key] != expected_norm:
                violations.append(f"{theme_path.name} drift {mode}.{key}: actual={actual[key]} expected={expected_norm}")
        extras = sorted(set(actual) - set(expected))
        if extras:
            violations.append(f"{theme_path.name} unexpected extra {mode} tokens: {extras}")

    grad_expected: dict[str, str] = data["brandGradient"]
    grad_actual = blocks["gradient"]
    if not grad_actual:
        violations.append(f"{theme_path.name} missing TOKEN_GRADIENT markers or colors")
    else:
        for key in ("start", "end"):
            expected_norm = rgba_to_hex(normalize_hex(grad_expected[key]))
            if key not in grad_actual:
                violations.append(f"{theme_path.name} missing gradient.{key}")
            elif grad_actual[key] != expected_norm:
                violations.append(
                    f"{theme_path.name} drift gradient.{key}: actual={grad_actual[key]} expected={expected_norm}"
                )
    return violations


def _strip_comments_for_scan(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.DOTALL)
    out_lines: list[str] = []
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("//"):
            out_lines.append("")
            continue
        # Preserve URL schemes like https:// while trimming trailing // comments.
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
    violations: list[str] = []
    if not zh_keys or not en_keys:
        return [f"{i18n_path.name} missing zh or en key map (zh={len(zh_keys)}, en={len(en_keys)})"]
    missing_in_en = sorted(zh_keys - en_keys)
    missing_in_zh = sorted(en_keys - zh_keys)
    if missing_in_en:
        violations.append(f"{i18n_path.name} keys missing in en: {missing_in_en}")
    if missing_in_zh:
        violations.append(f"{i18n_path.name} keys missing in zh: {missing_in_zh}")
    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate mobile design tokens against Web CSS.")
    parser.add_argument("--tokens", type=Path, default=TOKENS_PATH)
    parser.add_argument("--theme-css", type=Path, default=THEME_CSS_PATH)
    parser.add_argument("--tailwind-css", type=Path, default=TAILWIND_CSS_PATH)
    parser.add_argument("--ios-theme", type=Path)
    parser.add_argument("--android-theme", type=Path)
    args = parser.parse_args(argv)

    violations = validate_design_tokens(args.tokens, args.theme_css, args.tailwind_css)
    if args.ios_theme is not None:
        violations.extend(validate_mobile_theme_file(args.tokens, args.ios_theme, "ios"))
    if args.android_theme is not None:
        violations.extend(validate_mobile_theme_file(args.tokens, args.android_theme, "android"))
    if violations:
        print("mobile design tokens check failed:", file=sys.stderr)
        for item in violations:
            print(f"  - {item}", file=sys.stderr)
        return 1
    print("OK: mobile design tokens match Web CSS source")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
