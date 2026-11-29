"""Paragraph style names of a Word document, looked up in one pass instead of once per paragraph.

[INPUT]
- python-docx ``docx.oxml.styles.CT_Styles`` (POS: the raw ``w:style`` elements; read once, no style objects are built)
- python-docx ``docx.styles.BabelFish`` (POS: turns Word's internal style names such as "heading 1" into the UI names python-docx reports)

[OUTPUT]
- ParagraphStyleNames: the name python-docx reports for a paragraph (``Paragraph.style.name``), from a table built on first use

[POS]
``Paragraph.style`` walks every style of the document on each call, parsing each style's type and default flag, and does
so again for every paragraph that names no style. On a document of short paragraphs that was 94% of the parse time
(0.5 ms per paragraph with the styles of Word's default template). The table is built once and answers with the rules
python-docx applies: a paragraph without a style id, with an unknown id, or whose id belongs to a style that is not a
paragraph style (a style without ``w:type`` included) takes the document's default paragraph style. One difference is
deliberate: a style id is matched as a plain string, where python-docx splices it into an XPath expression that fails
on ids containing a double quote.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from docx.oxml.styles import CT_Style, CT_Styles
    from docx.oxml.text.paragraph import CT_P
    from docx.styles.styles import Styles


def _ui_name(style: CT_Style) -> str | None:
    from docx.styles import BabelFish

    name = style.name_val
    return None if name is None else BabelFish.internal2ui(name)


class ParagraphStyleNames:
    """Style name of a paragraph element, resolved against a table built when the first paragraph asks."""

    def __init__(self, styles: Styles) -> None:
        self._styles_element = cast("CT_Styles", styles.element)
        self._default_name: str | None = None
        self._by_id: dict[str, str | None] | None = None

    def of(self, paragraph: CT_P) -> str | None:
        """The name ``Paragraph.style.name`` gives for ``paragraph``; ``None`` when the style has no name."""
        by_id = self._by_id if self._by_id is not None else self._build()
        style_id = paragraph.style
        if not style_id:
            return self._default_name
        return by_id.get(style_id, self._default_name)

    def _build(self) -> dict[str, str | None]:
        from docx.enum.style import WD_STYLE_TYPE

        default = self._styles_element.default_for(WD_STYLE_TYPE.PARAGRAPH)  # type: ignore[no-untyped-call]
        self._default_name = _ui_name(default) if default is not None else None

        by_id: dict[str, str | None] = {}
        for style in self._styles_element.style_lst:
            style_id = style.styleId
            if style_id:
                # The first style with an id answers for it, whatever its type; a non-paragraph one means the default.
                by_id.setdefault(
                    style_id, _ui_name(style) if style.type == WD_STYLE_TYPE.PARAGRAPH else self._default_name
                )
        self._by_id = by_id
        return by_id
