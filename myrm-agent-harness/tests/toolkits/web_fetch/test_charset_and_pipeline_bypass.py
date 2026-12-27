"""Comprehensive Unit tests for CharsetDetector and Pipeline structured data bypass."""

import json
import tracemalloc

import pytest

from myrm_agent_harness.toolkits.web_fetch.fetchers.protocols import FetcherType, FetchResult
from myrm_agent_harness.toolkits.web_fetch.processing import pipeline as pipeline_module
from myrm_agent_harness.toolkits.web_fetch.processing.charset_detector import (
    _normalize_encoding_name,
    detect_and_decode_html,
    probe_meta_charset,
)
from myrm_agent_harness.toolkits.web_fetch.processing.pipeline import PRETTY_JSON_MAX_CHARS, ContentPipeline
from myrm_agent_harness.utils.content_sniff import classify_payload


def test_normalize_encoding_name() -> None:
    assert _normalize_encoding_name(None) is None
    assert _normalize_encoding_name("") is None
    assert _normalize_encoding_name("GB2312") == "gb18030"
    assert _normalize_encoding_name("GBK") == "gb18030"
    assert _normalize_encoding_name("utf-8") == "utf-8"
    assert _normalize_encoding_name("Big5") == "big5"
    assert _normalize_encoding_name("Shift_JIS") == "shift_jis"
    assert _normalize_encoding_name("euc-jp") == "euc_jp"
    assert _normalize_encoding_name("euc-kr") == "euc_kr"
    assert _normalize_encoding_name("latin1") == "cp1252"
    assert _normalize_encoding_name("ISO-8859-1") == "cp1252"
    assert _normalize_encoding_name("Windows-1252") == "cp1252"
    assert _normalize_encoding_name("custom-enc") == "custom-enc"


def test_empty_bytes_charset() -> None:
    text, enc = detect_and_decode_html(b"")
    assert text == ""
    assert enc == "utf-8"
    assert probe_meta_charset(b"") is None


def test_meta_charset_detection_gb2312() -> None:
    html_gbk = '<html><head><meta charset="gb2312"><title>测试标题</title></head><body>通知内容</body></html>'.encode(
        "gb18030"
    )
    detected = probe_meta_charset(html_gbk)
    assert detected == "gb18030"
    text, enc = detect_and_decode_html(html_gbk)
    assert enc == "gb18030"
    assert "测试标题" in text
    assert "通知内容" in text


def test_meta_http_equiv_charset_detection_gbk() -> None:
    html_gbk = (
        '<html><head><meta http-equiv="Content-Type" content="text/html; charset=gbk">'
        "<title>政府申报通知</title></head><body>截止日期2026年</body></html>"
    ).encode("gb18030")
    detected = probe_meta_charset(html_gbk)
    assert detected == "gb18030"
    text, enc = detect_and_decode_html(html_gbk)
    assert enc == "gb18030"
    assert "政府申报通知" in text


def test_meta_invalid_encoding_fallback() -> None:
    html_invalid_meta = (
        b'<html><head><meta charset="invalid_fake_encoding_xyz"><title>Fallback</title></head><body>Hello</body></html>'
    )
    detected = probe_meta_charset(html_invalid_meta)
    assert detected == "invalid-fake-encoding-xyz"
    text, enc = detect_and_decode_html(html_invalid_meta)
    assert enc == "utf-8"
    assert "Fallback" in text


def test_header_invalid_encoding_fallback() -> None:
    html_valid = b"<html><head><title>Fallback</title></head><body>Hello</body></html>"
    text, enc = detect_and_decode_html(html_valid, header_encoding="invalid_fake_xyz")
    assert enc == "utf-8"
    assert "Fallback" in text


def test_shift_jis_detection() -> None:
    html_sjis = '<html><head><meta charset="Shift_JIS"><title>テスト</title></head><body>お知らせ</body></html>'.encode(
        "shift_jis"
    )
    text, enc = detect_and_decode_html(html_sjis)
    assert enc == "shift_jis"
    assert "テスト" in text


def test_euc_kr_detection() -> None:
    html_euckr = '<html><head><meta charset="euc-kr"><title>한국어</title></head><body>환영합니다</body></html>'.encode(
        "euc_kr"
    )
    text, enc = detect_and_decode_html(html_euckr)
    assert enc == "euc_kr"
    assert "한국어" in text


def test_big5_detection() -> None:
    html_big5 = '<html><head><meta charset="big5"><title>繁體中文</title></head><body>歡迎光臨</body></html>'.encode(
        "big5"
    )
    text, enc = detect_and_decode_html(html_big5)
    assert enc == "big5"
    assert "繁體中文" in text


def test_utf8_fallback_clean() -> None:
    html_utf8 = b"<html><head><title>Modern Page</title></head><body>Hello world!</body></html>"
    text, enc = detect_and_decode_html(html_utf8)
    assert enc == "utf-8"
    assert "Modern Page" in text


def test_header_encoding_explicit() -> None:
    html_gbk = "<html><head><title>GBK Header</title></head><body>中文内容</body></html>".encode("gb18030")
    text, enc = detect_and_decode_html(html_gbk, header_encoding="gbk")
    assert enc == "gb18030"
    assert "中文内容" in text


def _undeclared_page(text: str) -> str:
    """A page with no charset declaration, long enough for the identification to have evidence to judge."""
    return "<html><body>" + "".join(f"<p>{text}</p>\n" for _ in range(4)) + "</body></html>"


def test_raw_cjk_fallback_no_meta() -> None:
    page = _undeclared_page("这是一段没有meta标签的纯GBK中文通知段落内容。政府今天发布了新的通知。")
    text, enc = detect_and_decode_html(page.encode("gb18030"))
    assert enc == "gb18030"
    assert text == page


def test_raw_shift_jis_fallback_no_meta() -> None:
    page = _undeclared_page("これは日本語のテキストです。お知らせ：本日の営業時間は十時から十八時までです。")
    text, enc = detect_and_decode_html(page.encode("shift_jis"))
    assert enc == "cp932"
    assert text == page


def test_raw_euc_kr_fallback_no_meta() -> None:
    page = _undeclared_page("안녕하세요 이것은 한국어 텍스트입니다. 오늘의 뉴스를 전해 드리겠습니다.")
    text, enc = detect_and_decode_html(page.encode("euc_kr"))
    assert enc == "cp949"
    assert text == page


def test_raw_big5_fallback_no_meta() -> None:
    # Big5 bytes are also valid GB18030, so a GB18030-first trial would read this whole page as mojibake.
    page = _undeclared_page("這是一段繁體中文測試內容。歡迎光臨，今天的新聞報導如下：政府宣布新的經濟政策。")
    text, enc = detect_and_decode_html(page.encode("big5"))
    assert enc == "cp950"
    assert text == page


def test_partial_undeclared_page_drops_only_the_cut_character() -> None:
    # The page ends in a two-byte character: cutting one byte splits it, cutting two removes it whole.
    head = _undeclared_page("これは日本語のテキストです。お知らせ：本日の営業時間は十時から十八時までです。")
    page = head.removesuffix("</body></html>") + "<p>お知らせ"
    body = page.encode("shift_jis")
    for cut in (body[:-1], body[:-2]):
        text, enc = detect_and_decode_html(cut, partial=True)
        assert enc == "cp932"
        assert text == page[:-1]


def test_undecodable_body_with_an_unknown_header_is_read_as_utf8_with_replacements() -> None:
    # No legacy encoding identifies these bytes; an unknown declared charset must neither raise nor be used.
    body = bytes(range(0x80, 0x100)) * 3
    text, enc = detect_and_decode_html(body, header_encoding="invalid_fake_xyz")
    assert enc == "utf-8"
    assert text == body.decode("utf-8", errors="replace")


def test_meta_declared_windows_1252_keeps_its_curly_quotes() -> None:
    # Latin-1 has no quotes or dashes in 0x80-0x9F, where this page keeps them, so it would decode them as controls.
    page = (
        '<html><head><meta charset="windows-1252"></head>'
        "<body><p>Don\u2019t \u201cquote\u201d \u2014 \u20ac5</p></body></html>"
    )
    text, enc = detect_and_decode_html(page.encode("cp1252"))
    assert enc == "cp1252"
    assert text == page


def test_a_server_default_charset_yields_to_the_page_declaration() -> None:
    # Servers that send ISO-8859-1 for every page must not override the page's own GBK declaration.
    page = '<html><head><meta charset="gbk"></head><body><p>中文内容测试</p></body></html>'
    text, enc = detect_and_decode_html(page.encode("gb18030") + b"\xff", header_encoding="ISO-8859-1")
    assert enc == "gb18030"
    assert text == page + "\ufffd"


def test_meta_declared_windows_1252_with_an_undefined_byte_stays_windows_1252() -> None:
    # 0x81 has no Windows-1252 character: the page is still Windows-1252, not UTF-8 with replacements throughout.
    page = '<html><head><meta charset="windows-1252"></head><body><p>Don\u2019t \u201cquote\u201d</p></body></html>'
    body = page.encode("cp1252") + b"\x81"
    text, enc = detect_and_decode_html(body)
    assert enc == "cp1252"
    assert text == body.decode("cp1252", errors="replace")


@pytest.mark.parametrize(
    ("text", "codec", "header"),
    [
        ("<p>Größe und Übung für Mädchen und Köln ü", "utf-8", None),
        ("<p>春眠不觉晓，处处闻啼鸟。夜来风雨声，花落知多少", "utf-8", None),
        ("<p>春眠不觉晓，处处闻啼鸟。夜来风雨声，花落知多少", "gb18030", "gbk"),
        ("<p>これは日本語のテキストです。吾輩は猫である", "shift_jis", "shift_jis"),
        ("<p>대한민국은 민주공화국이다. 한글은 세종대왕이 창제하였다", "euc_kr", "euc-kr"),
        ("<p>這是一段繁體中文測試內容。歡迎光臨", "big5", "big5"),
    ],
    ids=["utf-8-latin", "utf-8-cjk", "gbk", "shift_jis", "euc_kr", "big5"],
)
def test_partial_body_drops_the_character_cut_in_half(text: str, codec: str, header: str | None) -> None:
    cut = text.encode(codec)[:-1]

    decoded, enc = detect_and_decode_html(cut, header, partial=True)

    assert enc == codec
    assert decoded == text[:-1]


def test_pipeline_json_data_bypass() -> None:
    pipeline = ContentPipeline()
    raw_json = json.dumps({"status": "success", "data": [{"id": 1, "name": "item"}]})
    fetch_res = FetchResult(
        html=raw_json,
        url="https://api.example.com/v1/items",
        status_code=200,
        headers={"content-type": "application/json; charset=utf-8"},
        fetcher_type=FetcherType.HTTP,
    )
    doc = pipeline.process(fetch_res)
    assert doc is not None
    assert "```json" in doc.page_content
    assert '"status": "success"' in doc.page_content
    assert doc.metadata["url"] == "https://api.example.com/v1/items"


def test_pipeline_xml_data_bypass() -> None:
    pipeline = ContentPipeline()
    raw_xml = "<rss version='2.0'><channel><title>News Feed</title></channel></rss>"
    fetch_res = FetchResult(
        html=raw_xml,
        url="https://example.com/feed.xml",
        status_code=200,
        headers={"content-type": "application/xml"},
        fetcher_type=FetcherType.HTTP,
    )
    doc = pipeline.process(fetch_res)
    assert doc is not None
    assert "```xml" in doc.page_content
    assert "News Feed" in doc.page_content


# json.loads gives up with RecursionError from about 10,000 levels of nesting on CPython 3.13, from a body of 20 KB.
_PAST_THE_PARSER_LIMIT = 12_000
_NESTED_BODIES = [
    pytest.param("[" * _PAST_THE_PARSER_LIMIT + "]" * _PAST_THE_PARSER_LIMIT, id="arrays"),
    pytest.param('{"a":' * _PAST_THE_PARSER_LIMIT + "1" + "}" * _PAST_THE_PARSER_LIMIT, id="objects"),
]


def _json_shaped(body: str, content_type: str) -> FetchResult:
    """The result a fetcher hands over for such a response, its payload kind derived the way the fetchers derive it."""
    return FetchResult(
        html=body,
        url="https://api.example.com/v1/deep",
        status_code=200,
        headers={"content-type": content_type},
        fetcher_type=FetcherType.HTTP,
        kind=classify_payload(content_type, body.encode()),
    )


@pytest.mark.parametrize("body", _NESTED_BODIES)
def test_the_nesting_used_here_is_past_what_json_loads_accepts(body: str) -> None:
    # If a newer interpreter raises the limit, the cases below would pass without testing anything: raise the depth.
    with pytest.raises(RecursionError):
        json.loads(body)


@pytest.mark.parametrize("body", _NESTED_BODIES)
def test_declared_json_nested_past_the_parser_limit_is_delivered_as_the_text_it_is(body: str) -> None:
    doc = ContentPipeline().process(_json_shaped(body, "application/json"))

    assert doc is not None and doc.page_content == body


@pytest.mark.parametrize("body", _NESTED_BODIES)
def test_web_page_whose_body_is_nested_past_the_parser_limit_falls_back_to_the_page_conversion(body: str) -> None:
    doc = ContentPipeline().process(_json_shaped(body, "text/html"))

    # Whether the converter finds anything to read in such a body is its own business; the JSON fence is not it.
    assert doc is None or not doc.page_content.startswith("```json")


# json.loads takes nesting that the pure-Python encoder cannot write: iterencode raises RecursionError from about a
# thousand levels. json.loads itself gives up from about 10,000 levels, earlier when its caller has already used C
# recursion (a 9,998-level body read through the pipeline under pytest is past it); 9,000 levels, an 18 KB body, is
# clear of that.
_PAST_LAZY_INDENTING = 1_500
_NEAR_THE_PARSER_LIMIT = 9_000


def _nested(depth: int) -> str:
    return "[" * depth + "]" * depth


@pytest.mark.parametrize("depth", [_PAST_LAZY_INDENTING, _NEAR_THE_PARSER_LIMIT])
def test_the_nesting_used_here_is_past_what_the_lazy_indenting_writes(depth: int) -> None:
    # If a newer interpreter lifts the limit, the cases below would pass without testing the fallback: raise the depth.
    with pytest.raises(RecursionError):
        list(json.JSONEncoder(indent=2).iterencode(json.loads(_nested(depth))))


@pytest.mark.parametrize("depth", [_PAST_LAZY_INDENTING, _NEAR_THE_PARSER_LIMIT])
def test_json_nested_too_deep_to_be_indented_lazily_is_written_compact(depth: int) -> None:
    doc = ContentPipeline().process(_json_shaped(_nested(depth), "application/json"))

    assert doc is not None and doc.page_content == f"```json\n{_nested(depth)}\n```"


def test_a_page_nested_to_the_parser_limit_costs_the_process_a_few_megabytes_not_hundreds() -> None:
    # Indented, this 18 KB body is 162 million characters; before the budget, a 20 KB one cost a process 635 MB.
    body = _nested(_NEAR_THE_PARSER_LIMIT)
    tracemalloc.start()
    try:
        doc = ContentPipeline().process(_json_shaped(body, "application/json"))
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert doc is not None and len(doc.page_content) < 2 * len(body)
    assert peak < 50_000_000


def test_json_within_the_budget_is_written_exactly_as_json_dumps_indents_it() -> None:
    # About 2 MB of text holding every kind of value: the size at which the budget is judged most often.
    records = [
        {"id": i, "name": f"naïve 日本語 {i}", "tags": ["a", None, True, 1.5], "nested": {"k": [i, {"z": "é"}]}}
        for i in range(18_000)
    ]
    indented = json.dumps(records, indent=2, ensure_ascii=False)
    assert len(indented) < PRETTY_JSON_MAX_CHARS

    doc = ContentPipeline().process(_json_shaped(json.dumps(records, ensure_ascii=False), "application/json"))

    assert doc is not None and doc.page_content == f"```json\n{indented}\n```"


def test_json_that_is_not_deep_but_whose_indented_text_passes_the_budget_is_written_compact() -> None:
    # 500 levels are within what the lazy indenting writes; the 9,000 values at the bottom each carry 1,002 spaces.
    body = "[" * 500 + ",".join(["1"] * 9_000) + "]" * 500
    assert len(json.dumps(json.loads(body), indent=2)) > PRETTY_JSON_MAX_CHARS

    doc = ContentPipeline().process(_json_shaped(body, "application/json"))

    assert doc is not None and doc.page_content == f"```json\n{body}\n```"


@pytest.mark.parametrize(("room", "compact"), [(0, False), (-1, True)], ids=["fills-the-budget", "one-over-it"])
def test_the_budget_is_in_characters_of_the_indented_text(
    monkeypatch: pytest.MonkeyPatch, room: int, compact: bool
) -> None:
    value = {"items": [{"id": 1, "name": "ø"}, {"id": 2, "name": "b"}], "ok": True}
    indented = json.dumps(value, indent=2, ensure_ascii=False)
    monkeypatch.setattr(pipeline_module, "PRETTY_JSON_MAX_CHARS", len(indented) + room)

    doc = ContentPipeline().process(_json_shaped(json.dumps(value), "application/json"))

    written = json.dumps(value, separators=(",", ":"), ensure_ascii=False) if compact else indented
    assert doc is not None and doc.page_content == f"```json\n{written}\n```"


@pytest.mark.parametrize("body", ["123", '"text"', "null", "true"])
def test_a_json_scalar_is_written_as_itself(body: str) -> None:
    doc = ContentPipeline().process(_json_shaped(body, "application/json"))

    assert doc is not None and doc.page_content == f"```json\n{body}\n```"
