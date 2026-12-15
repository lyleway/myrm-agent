"""Comprehensive Unit tests for CharsetDetector and Pipeline structured data bypass."""

import json

import pytest

from myrm_agent_harness.toolkits.web_fetch.fetchers.protocols import FetcherType, FetchResult
from myrm_agent_harness.toolkits.web_fetch.processing.charset_detector import (
    _normalize_encoding_name,
    detect_and_decode_html,
    probe_meta_charset,
)
from myrm_agent_harness.toolkits.web_fetch.processing.pipeline import ContentPipeline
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
    assert _normalize_encoding_name("latin1") == "iso-8859-1"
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


def test_raw_cjk_fallback_no_meta() -> None:
    raw_gbk = "这是一段没有meta标签的纯GBK中文通知段落内容".encode("gb18030")
    text, enc = detect_and_decode_html(raw_gbk)
    assert enc == "gb18030"
    assert "纯GBK中文通知" in text


def test_raw_shift_jis_fallback_no_meta() -> None:
    raw_sjis = "これは日本語のテキストです。".encode("shift_jis")
    # Shift-JIS without meta or header will be tried in CJK ladder
    text, _ = detect_and_decode_html(raw_sjis)
    assert text != ""


def test_raw_euc_kr_fallback_no_meta() -> None:
    raw_euckr = "안녕하세요 이것은 한국어 텍스트입니다.".encode("euc_kr")
    text, _ = detect_and_decode_html(raw_euckr)
    assert text != ""


def test_raw_big5_fallback_no_meta() -> None:
    raw_big5 = "這是一段繁體中文測試內容。".encode("big5")
    text, _ = detect_and_decode_html(raw_big5)
    assert text != ""


def test_binary_unrecognized_fallback() -> None:
    # Random un-decodable byte sequence
    un_decodable = bytes([0x80, 0x81, 0xFF, 0xFE, 0x00, 0x12, 0x8F, 0x9F])
    text, enc = detect_and_decode_html(un_decodable)
    assert isinstance(text, str)
    assert enc in ("utf-8", "gb18030", "shift_jis")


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


def test_json_nested_past_python_recursion_limit_but_within_the_parser_limit_is_still_pretty_printed() -> None:
    depth = 1_500
    doc = ContentPipeline().process(_json_shaped("[" * depth + "]" * depth, "application/json"))

    assert doc is not None and doc.page_content.startswith("```json\n[\n  [")
