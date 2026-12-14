"""WCAG contrast of text as the page paints it, for Chrome E2E checks of what a user can read.

[INPUT]
- (none: a script the page runs, and the threshold it is judged against)

[OUTPUT]
- CONTRAST_OF_JS: a JavaScript expression; evaluated in a page it is a function from an element to the contrast ratio of its text
  colour against the colours painted behind it
- MIN_CONTRAST: the lowest ratio normal-size text may have
- assert_legible: fails when a reading holds a ratio below ``MIN_CONTRAST``

[POS]
Shared by the Chrome E2E checks whose subject is a screen's look (``chrome_tool_context_cost.py``, ``chrome_ptc_trace_card.py``).
The backdrop is the stack of backgrounds from the page down to the element, mixed as the browser mixes them, so a text colour with
an alpha channel or a translucent panel is judged by what reaches the eye, not by the class names that produced it.
"""

from __future__ import annotations

# The checked text is 11 to 14 px, so the WCAG 2.x AA ratio for normal text applies.
MIN_CONTRAST = 4.5

CONTRAST_OF_JS = r"""(() => {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 1;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  const rgba = (css) => {
    ctx.clearRect(0, 0, 1, 1);
    ctx.fillStyle = '#000';
    ctx.fillStyle = css;
    ctx.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
    return { r, g, b, a: a / 255 };
  };
  const over = (top, under) => {
    const a = top.a + under.a * (1 - top.a);
    const mix = (t, u) => (t * top.a + u * under.a * (1 - top.a)) / a;
    return { r: mix(top.r, under.r), g: mix(top.g, under.g), b: mix(top.b, under.b), a };
  };
  const backdropOf = (el) => {
    const layers = [];
    for (let node = el; node; node = node.parentElement) layers.unshift(getComputedStyle(node).backgroundColor);
    const page = { r: 255, g: 255, b: 255, a: 1 };
    return layers.reduce((under, css) => {
      const layer = rgba(css);
      return layer.a > 0 ? over(layer, under) : under;
    }, page);
  };
  const channel = (value) => {
    const s = value / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  const luminance = (c) => 0.2126 * channel(c.r) + 0.7152 * channel(c.g) + 0.0722 * channel(c.b);
  return (el) => {
    const back = backdropOf(el);
    const fore = over(rgba(getComputedStyle(el).color), back);
    const [hi, lo] = [luminance(fore), luminance(back)].sort((x, y) => y - x);
    return Math.round(((hi + 0.05) / (lo + 0.05)) * 100) / 100;
  };
})()"""


def assert_legible(contrast: object, *, where: str) -> None:
    """Every named reading in ``contrast`` (name to ratio) reaches ``MIN_CONTRAST``; there is at least one."""
    assert isinstance(contrast, dict) and contrast, where
    low = {name: ratio for name, ratio in contrast.items() if float(ratio) < MIN_CONTRAST}
    assert not low, f"{where}: text below {MIN_CONTRAST}:1 against its background: {low} (all: {contrast})"
