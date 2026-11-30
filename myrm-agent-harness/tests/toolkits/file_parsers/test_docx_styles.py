"""ParagraphStyleNames answers what python-docx's ``Paragraph.style.name`` answers, from one pass over the styles.

python-docx is the oracle. Documents are built to reach each branch of its style resolution (no style, known id, unknown
id, empty id, id of a character/table/numbering style, duplicate ids, no default style, several defaults, nameless
styles) and a seeded pass reshuffles the style table at random. The two deliberate differences have their own tests.
"""

from __future__ import annotations

import copy
import json
import random
from collections.abc import Callable
from pathlib import Path
from unittest.mock import PropertyMock, patch

import pytest
from docx import Document
from docx.document import Document as DocumentType
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.ns import qn
from docx.oxml.styles import CT_Styles
from docx.text.paragraph import Paragraph

from myrm_agent_harness.toolkits.file_parsers import DocxParser
from myrm_agent_harness.toolkits.file_parsers.docx import DocxOutputFormat
from myrm_agent_harness.toolkits.file_parsers.docx_styles import ParagraphStyleNames

STYLE_TYPES = [WD_STYLE_TYPE.PARAGRAPH, WD_STYLE_TYPE.CHARACTER, WD_STYLE_TYPE.TABLE, WD_STYLE_TYPE.LIST]


def _oracle(paragraph: Paragraph) -> str | None:
    style = paragraph.style
    return style.name if style is not None else None


def _one_paragraph_per_style_id(doc: DocumentType) -> list[Paragraph]:
    """Paragraphs naming no style, an empty id, an unknown id, and every id the style table defines."""
    ids: list[str | None] = [None, "", "NoSuchStyle"]
    ids += [element.styleId for element in doc.styles.element.style_lst if element.styleId]
    paragraphs = []
    for style_id in ids:
        paragraph = doc.add_paragraph(f"text {style_id}")
        paragraph._p.style = style_id
        paragraphs.append(paragraph)
    return paragraphs


def _assert_matches_oracle(doc: DocumentType) -> None:
    paragraphs = _one_paragraph_per_style_id(doc)
    names = ParagraphStyleNames(doc.styles)
    for paragraph in paragraphs:
        assert names.of(paragraph._p) == _oracle(paragraph), paragraph._p.style


def _plain(doc: DocumentType) -> None:
    """The default template: paragraph, character, table and numbering styles with Word's lower-case internal names."""


def _first_duplicate_answers(doc: DocumentType) -> None:
    clone = copy.deepcopy(doc.styles["Heading 1"].element)
    clone.name_val = "Shadow"
    doc.styles.element.append(clone)


def _character_style_shadows_paragraph_style(doc: DocumentType) -> None:
    heading = doc.styles["Heading 1"].element
    shadow = copy.deepcopy(heading)
    shadow.type = WD_STYLE_TYPE.CHARACTER
    shadow.name_val = "Shadow"
    heading.addprevious(shadow)


def _no_default_style(doc: DocumentType) -> None:
    for element in doc.styles.element.style_lst:
        element.default = None


def _last_default_answers(doc: DocumentType) -> None:
    for name in ("Heading 1", "Title"):
        doc.styles[name].element.default = True


def _nameless_styles(doc: DocumentType) -> None:
    for name in ("Heading 1", "Normal"):
        element = doc.styles[name].element
        element.remove(element.find(qn("w:name")))


def _style_without_type(doc: DocumentType) -> None:
    del doc.styles["Heading 1"].element.attrib[qn("w:type")]


def _style_without_id(doc: DocumentType) -> None:
    clone = copy.deepcopy(doc.styles["Heading 2"].element)
    del clone.attrib[qn("w:styleId")]
    doc.styles.element.insert(0, clone)


@pytest.mark.parametrize(
    "mutate",
    [
        _plain,
        _first_duplicate_answers,
        _character_style_shadows_paragraph_style,
        _no_default_style,
        _last_default_answers,
        _nameless_styles,
        _style_without_type,
        _style_without_id,
    ],
)
def test_matches_python_docx_on_every_branch(mutate: Callable[[DocumentType], None]) -> None:
    doc = Document()
    mutate(doc)
    _assert_matches_oracle(doc)


@pytest.mark.parametrize("seed", range(40))
def test_matches_python_docx_on_a_shuffled_style_table(seed: int) -> None:
    rng = random.Random(seed)
    doc = Document()
    elements = list(doc.styles.element.style_lst)
    for element in rng.sample(elements, k=rng.randint(1, 12)):
        action = rng.choice(["default_on", "default_off", "retype", "typeless", "duplicate", "nameless", "idless"])
        if action == "default_on":
            element.default = True
        elif action == "default_off":
            element.default = None
        elif action == "retype":
            element.type = rng.choice(STYLE_TYPES)
        elif action == "typeless" and qn("w:type") in element.attrib:
            del element.attrib[qn("w:type")]
        elif action == "duplicate":
            clone = copy.deepcopy(element)
            clone.name_val = f"Copy of {element.name_val}"
            rng.choice(elements).addprevious(clone)
        elif action == "nameless" and element.find(qn("w:name")) is not None:
            element.remove(element.find(qn("w:name")))
        elif action == "idless" and qn("w:styleId") in element.attrib:
            del element.attrib[qn("w:styleId")]
    _assert_matches_oracle(doc)


def test_style_id_with_a_double_quote_is_matched_as_a_plain_string() -> None:
    doc = Document()
    doc.styles.add_style("Text A", WD_STYLE_TYPE.PARAGRAPH).style_id = 'Text"A"'
    paragraph = doc.add_paragraph("x")
    paragraph._p.style = 'Text"A"'

    assert ParagraphStyleNames(doc.styles).of(paragraph._p) == "Text A"


def test_styles_are_read_once_however_many_paragraphs_ask() -> None:
    doc = Document()
    paragraphs = _one_paragraph_per_style_id(doc) * 5
    names = ParagraphStyleNames(doc.styles)

    with patch.object(CT_Styles, "default_for", autospec=True, side_effect=CT_Styles.default_for) as table_builds:
        for paragraph in paragraphs:
            names.of(paragraph._p)

    assert table_builds.call_count == 1


@pytest.mark.asyncio
async def test_document_without_paragraphs_never_reads_the_styles(tmp_path: Path) -> None:
    doc = Document()
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "cell text"
    path = tmp_path / "table_only.docx"
    doc.save(str(path))

    with patch.object(CT_Styles, "default_for", autospec=True, side_effect=AssertionError("styles were read")):
        result = await DocxParser().parse(str(path))

    assert "cell text" in result


@pytest.mark.asyncio
async def test_structure_names_unstyled_paragraphs_normal_when_the_document_has_no_default_style(
    tmp_path: Path,
) -> None:
    doc = Document()
    _no_default_style(doc)
    doc.add_paragraph("plain body")
    path = tmp_path / "no_default.docx"
    doc.save(str(path))

    result = await DocxParser(output_format="structure").parse(str(path))

    assert json.loads(result)["elements"][0]["style"] == "Normal"


@pytest.mark.asyncio
@pytest.mark.parametrize("output_format", ["markdown", "structure"])
async def test_parsing_never_asks_python_docx_for_a_paragraph_style(
    tmp_path: Path, output_format: DocxOutputFormat
) -> None:
    """``Paragraph.style`` rescans every style per call; output tests cannot see it come back, so this one does."""
    doc = Document()
    doc.add_heading("Title", level=1)
    doc.add_paragraph("body")
    path = tmp_path / "styled.docx"
    doc.save(str(path))

    with patch.object(
        Paragraph, "style", new_callable=PropertyMock, side_effect=AssertionError("per-paragraph lookup")
    ):
        result = await DocxParser(output_format=output_format).parse(str(path))

    assert "Title" in result
