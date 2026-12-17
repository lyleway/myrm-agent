"""Architecture gate: the browser toolkit takes page screenshots only through ``utils/page_screenshot.py``.

A direct ``page.screenshot`` (or a CDP ``Page.captureScreenshot``) has no usable time bound on a page with a stuck
cross-site iframe: the driver answers after about 150 s whatever ``timeout`` says, and the caller is held for all of it.
"""

from __future__ import annotations

import ast
from pathlib import Path

_BROWSER = Path(__file__).resolve().parents[2] / "src" / "myrm_agent_harness" / "toolkits" / "browser"
_EXIT = _BROWSER / "utils" / "page_screenshot.py"


def _screenshot_sites(source: str) -> list[tuple[int, str]]:
    """The places in ``source`` that reach a screenshot primitive: ``(line, what)``."""
    sites: list[tuple[int, str]] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr == "screenshot":
            sites.append((node.lineno, f".{node.attr}"))
        elif (
            isinstance(node, ast.Call)
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
            and "captureScreenshot" in node.args[0].value
        ):
            sites.append((node.lineno, node.args[0].value))
    return sites


def test_only_the_exit_reaches_a_screenshot_primitive() -> None:
    violations = [
        f"{path.relative_to(_BROWSER).as_posix()}:{line} {what}"
        for path in sorted(_BROWSER.rglob("*.py"))
        if path != _EXIT
        for line, what in _screenshot_sites(path.read_text(encoding="utf-8"))
    ]

    assert violations == [], "take screenshots through utils.page_screenshot.capture_page_screenshot: " + ", ".join(
        violations
    )


def test_the_exit_exists_and_does_take_the_screenshot() -> None:
    # Without this the gate above would pass vacuously after the exit was renamed or emptied.
    assert [what for _, what in _screenshot_sites(_EXIT.read_text(encoding="utf-8"))] == [".screenshot"]


class TestDetector:
    def test_a_page_screenshot_call_is_seen(self) -> None:
        assert _screenshot_sites("async def f(page):\n    return await page.screenshot(type='png')\n") == [
            (2, ".screenshot")
        ]

    def test_a_screenshot_method_taken_without_calling_it_is_seen(self) -> None:
        assert _screenshot_sites("shoot = page.screenshot\n") == [(1, ".screenshot")]

    def test_a_cdp_capture_is_seen(self) -> None:
        assert _screenshot_sites("async def f(cdp):\n    await cdp.send('Page.captureScreenshot', {})\n") == [
            (2, "Page.captureScreenshot")
        ]

    def test_the_exit_and_unrelated_names_are_not_flagged(self) -> None:
        source = (
            "'''Take a screenshot; Page.captureScreenshot is mentioned in prose only.'''\n"
            "async def f(page, step):\n"
            "    image = await capture_page_screenshot(page, budget_s=3.0)\n"
            "    return image, step.screenshot_b64\n"
        )

        assert _screenshot_sites(source) == []
