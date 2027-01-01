"""How much of a region of a captured page is the password mask, for the real-Chromium screenshot tests.

[INPUT]
- PIL.Image (POS: the decoded capture the tests crop the password field out of)

[OUTPUT]
- MASK_COLOUR, WHITE: the colour the driver paints over a masked element, and the page background
- colours: the colours of an RGB region with their pixel counts
- mask_share: the share of a region painted in the mask colour

[POS]
Pixel check shared by ``test_screenshot_password_mask_real_browser.py`` (the exit) and
``test_password_mask_entries_real_browser.py`` (the entries that call it): a masked field is a box of one colour, so the
share of that colour over the field's box says whether the capture hides it.
"""

from __future__ import annotations

from PIL import Image

MASK_COLOUR = (255, 0, 255)
WHITE = (255, 255, 255)


def colours(region: Image.Image) -> list[tuple[int, float | tuple[int, ...]]]:
    return list(region.getcolors(maxcolors=region.width * region.height) or [])


def mask_share(region: Image.Image, *, tolerance: int = 0) -> float:
    """The share of *region* painted in the mask colour, give or take ``tolerance`` levels per channel.

    A PNG keeps the colour exactly; a JPEG smears it by a few levels.
    """
    painted = sum(
        count
        for count, colour in colours(region)
        if isinstance(colour, tuple)
        and all(abs(level - mask) <= tolerance for level, mask in zip(colour, MASK_COLOUR, strict=True))
    )
    return painted / (region.width * region.height)
