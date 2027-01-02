#!/usr/bin/env python3
"""Cross-platform mobile design-token validator against Web CSS source.

[INPUT]
- `shared/config/design_tokens.json`
- `myrm-agent-frontend/src/app/theme-variables.css` & `tailwind-theme.css`
- Optional Swift/Kotlin `MyrmTheme` source file

[OUTPUT]
- Exit code 0 when design tokens match Web CSS variables, brand gradient,
  radii and native theme compile-time constants byte-for-byte.

[POS]
Shared CI gate module invoked directly or imported by iOS/Android structure gates.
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
    match = re.search(rf"{re.escape(selector)}\s*\{{", clean, re.MULTILINE)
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
    return {name.lower(): " ".join(val.split()) for name, val in CSS_DECL_RE.findall(clean[start : idx - 1])}


def normalize_hex(value: str) -> tuple[int, int, int, int]:
    match = HEX_RE.match(value.strip())
    if match is None:
        raise ValueError(f"invalid hex color: {value!r}")
    digits = match.group(1)
    r, g, b = int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16)
    a = int(digits[6:8], 16) if len(digits) == 8 else 255
    return (r, g, b, a)


def rgba_to_hex(rgba: tuple[int, int, int, int]) -> str:
    r, g, b, a = rgba
    return f"#{r:02x}{g:02x}{b:02x}" if a == 255 else f"#{r:02x}{g:02x}{b:02x}{a:02x}"


def argb_int_to_hex(argb: str) -> str:
    a, r, g, b = int(argb[0:2], 16), int(argb[2:4], 16), int(argb[4:6], 16), int(argb[6:8], 16)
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
        return (
            round(c1[0] * w1 + c2[0] * w2),
            round(c1[1] * w1 + c2[1] * w2),
            round(c1[2] * w1 + c2[2] * w2),
            round(c1[3] * w1 + c2[3] * w2),
        ), True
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
    if not isinstance(data, dict) or not isinstance(data.get("colors"), dict):
        return ["design_tokens.json must be an object containing 'colors'"]

    theme_css = theme_css_path.read_text(encoding="utf-8")
    tailwind_css = _strip_css_comments(tailwind_css_path.read_text(encoding="utf-8"))
    light_css = _extract_css_block(theme_css, ":root")
    dark_css = {**light_css, **_extract_css_block(theme_css, ".dark")}
    colors: dict[str, object] = data["colors"]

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
    endpoints = _extract_gradient_endpoints(light_css.get("--brand-logo-gradient", ""))
    if not isinstance(gradient, dict) or endpoints is None:
        violations.append("missing brandGradient or --brand-logo-gradient endpoints")
    else:
        for field, expected in (("start", endpoints[0]), ("end", endpoints[1])):
            val = gradient.get(field)
            if not isinstance(val, str) or not HEX_RE.match(val):
                violations.append(f"invalid brandGradient.{field}: {val!r}")
            elif rgba_to_hex(normalize_hex(val)) != expected:
                violations.append(f"drift brandGradient.{field}: token={val} css={expected}")

    if data.get("radii") != EXPECTED_RADII:
        violations.append(f"drift radii: token={data.get('radii')!r} expected={EXPECTED_RADII!r}")
    if light_css.get("--radius", "") != "0.5rem":
        violations.append(f"CSS --radius changed from 0.5rem to {light_css.get('--radius')!r}")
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
            modes[key][name[0].lower() + name[1:]] = argb_int_to_hex(argb)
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
