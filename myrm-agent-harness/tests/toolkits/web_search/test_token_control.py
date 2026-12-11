"""Token控制逻辑单元测试

验证 format_documents_with_metadata 的单篇 token 上限：不超限的文档原样保留，超限的优先在句子边界截断，
不丢文档、不加截断标记；以及 text_utils 的截断辅助函数。
"""

import pytest
from langchain_core.documents import Document

from myrm_agent_harness.utils.context_format import format_documents_with_metadata
from myrm_agent_harness.utils.text_utils import (
    find_sentence_boundary,
    get_token_count,
    truncate_by_tokens_with_boundary,
    truncate_text_to_tokens,
)

_PAGE_CHARS = 100_000
_SOURCE_CAP = 1500
# 10 个来源各 1,500 token，加来源头与关键词前缀
_TEN_SOURCES_CAP = 15_300


def _doc(n: int, content: str) -> Document:
    return Document(page_content=content, metadata={"url": f"https://example.com/{n}", "title": f"Doc {n}"})


def _filled(unit: str) -> str:
    return (unit * (_PAGE_CHARS // len(unit) + 1))[:_PAGE_CHARS]


# 单篇上限必须在这六种形状的整页内容（10 万字符）上都守住
HOSTILE_PAGES = {
    "zh_with_punctuation": _filled("这是一段带标点的中文内容，用来检验截断是否落在句子边界。"),
    "english": _filled("This is a detailed article about retrieval and agents. "),
    "zh_without_punctuation": _filled("这是没有任何标点符号的一长串中文文字"),
    "ascii_without_whitespace": _filled("abcdefghij0123456789"),
    "single_line_table_25000_columns": "| " + " | ".join(f"c{i}" for i in range(25_000)) + " |",
    "newlines_only": "\n" * _PAGE_CHARS,
}


class TestHelperFunctions:
    """辅助函数单元测试"""

    def testfind_sentence_boundary_paragraph(self):
        """段落边界优先级最高"""
        text = "First sentence.\n\nSecond paragraph. More text here."
        pos = find_sentence_boundary(text, 0.3)
        # 函数找到最后的句子边界（整个文本末尾）
        assert pos > 0 and text[:pos].endswith(".")

    def testfind_sentence_boundary_chinese(self):
        """中文句号边界"""
        text = "这是第一句。这是第二句。更多内容在这里"
        pos = find_sentence_boundary(text, 0.3)
        assert text[:pos].endswith("。")

    def testfind_sentence_boundary_english(self):
        """英文句号边界"""
        text = "First sentence. Second sentence. More content here"
        pos = find_sentence_boundary(text, 0.3)
        assert text[:pos].endswith(". ")

    def testfind_sentence_boundary_threshold(self):
        """最小阈值过滤"""
        text = "Short. " + "x" * 100
        pos = find_sentence_boundary(text, 0.8)  # 要求至少保留80%
        assert pos == -1  # "Short. "只占7%，不满足

    def test_truncate_text_no_truncate(self):
        """短文本无需截断"""
        text = "Short text."
        result = truncate_text_to_tokens(text, max_tokens=100)
        assert result == text

    def test_find_boundary_then_truncate(self):
        """在句子边界截断（通过 find_sentence_boundary 验证逻辑）"""
        text = "First sentence. Second sentence. Third sentence."
        truncated = text[:35]
        pos = find_sentence_boundary(truncated, 0.6)
        assert pos > 0
        assert truncated[:pos].rstrip() == "First sentence. Second sentence."

    def test_truncate_no_boundary_fallback(self):
        """无合适边界时 truncate_text_to_tokens 直接截断"""
        text = "x" * 100
        result = truncate_text_to_tokens(text, max_tokens=5)
        assert len(result) < len(text)

    def test_truncate_by_tokens_no_truncate(self):
        """token数未超限"""
        text = "This is a short text."
        result = truncate_by_tokens_with_boundary(text, max_tokens=100)
        assert result == text

    def testtruncate_by_tokens_with_boundary(self):
        """token截断在句子边界"""
        text = "First sentence. " * 20  # ~160 tokens
        result = truncate_by_tokens_with_boundary(text, max_tokens=50)
        token_count = get_token_count(result)
        assert token_count <= 50
        assert result.endswith("sentence.")

    def test_truncate_by_tokens_fallback(self):
        """tiktoken失败时回退到字符截断"""
        text = "x" * 1000

        # 模拟tiktoken不可用的场景（通过传入无效编码器）
        result = truncate_by_tokens_with_boundary(text, max_tokens=100, encoding_name="invalid_encoder")
        assert len(result) <= 405  # 100 * 4 + "..." 后缀

    def test_empty_text_truncation_boundary(self) -> None:
        """空文本和零max_tokens的边界情况"""
        assert truncate_by_tokens_with_boundary("", 100) == ""
        assert truncate_by_tokens_with_boundary("some text", 0) == ""
        assert truncate_by_tokens_with_boundary("", 0) == ""


class TestFormatDocumentsWithMetadata:
    """format_documents_with_metadata 基础功能测试"""

    def test_no_cap_keeps_content_whole(self) -> None:
        """没有上限时原样拼接，长内容也不截断"""
        long_content = "This is a test sentence. " * 2000
        docs = [_doc(1, long_content), _doc(2, "Content 2")]

        metadata, text = format_documents_with_metadata(docs)

        assert len(metadata) == 2
        assert "【1】" in text
        assert "【2】" in text
        assert long_content.strip() in text

    def test_max_content_tokens_control(self):
        """单文档token限制"""
        _metadata, text = format_documents_with_metadata(
            [_doc(1, "This is a test sentence. " * 50)], max_content_tokens=100
        )

        # Header约50 tokens + 内容<=100 tokens
        assert get_token_count(text) <= 160

    def test_url_deduplication(self):
        """URL去重和内容合并"""
        docs = [
            Document(page_content="Part 1", metadata={"url": "http://example.com", "title": "Same URL"}),
            Document(page_content="Part 2", metadata={"url": "http://example.com", "title": "Same URL"}),
            Document(page_content="Different", metadata={"url": "http://other.com", "title": "Other"}),
        ]

        metadata, text = format_documents_with_metadata(docs)

        assert len(metadata) == 2  # 只有2个唯一URL
        assert "Part 1" in text and "Part 2" in text  # 同一URL的内容都在

    def test_questions_prefix(self):
        """查询关键词前缀不占用单篇上限"""
        _metadata, text = format_documents_with_metadata(
            [_doc(1, "Content")], questions=["query1", "query2"], max_content_tokens=100
        )

        assert text.startswith("relevant results for keywords [query1, query2]:")
        assert "Content" in text


class TestPerDocumentCap:
    """单篇上限：不超限的原样保留，超限的在句子边界截断，不丢文档、不加截断标记"""

    def test_documents_under_the_cap_are_unchanged(self) -> None:
        """短摘要形态（Tavily 一类）与不设上限逐字节相同"""
        docs = [_doc(n, f"Short summary {n}. It stays well under the cap.") for n in range(10)]

        assert format_documents_with_metadata(docs, max_content_tokens=_SOURCE_CAP) == format_documents_with_metadata(
            docs
        )

    def test_short_documents_survive_next_to_long_ones(self) -> None:
        """同一批里只有超限的文档被截断"""
        docs = [_doc(1, "Short"), _doc(2, "x" * 5000), _doc(3, "Medium length content. " * 10)]

        metadata, text = format_documents_with_metadata(docs, max_content_tokens=100)

        assert len(metadata) == 3
        assert "Short" in text
        assert text.count("Medium length content.") == 10
        assert text.count("x") < 5000

    def test_every_document_keeps_its_source_and_label(self) -> None:
        """截断不丢文档：来源条目、标签与网址一个不少"""
        docs = [_doc(n, f"Sentence {n}. " * 5000) for n in range(10)]

        sources, text = format_documents_with_metadata(docs, max_content_tokens=200)

        assert [source["url"] for source in sources] == [f"https://example.com/{n}" for n in range(10)]
        assert all(f"【{n + 1}】 URL: https://example.com/{n}" in text for n in range(10))

    def test_cut_ends_on_a_sentence_boundary_without_a_marker(self) -> None:
        """截断落在句子边界，不追加截断标记"""
        _metadata, text = format_documents_with_metadata(
            [_doc(1, "The cat sat on the mat. " * 3000)], max_content_tokens=100
        )

        body = text.split("\n\n", 1)[1]
        assert body.endswith("mat.")
        assert "..." not in body and "runcated" not in body
        assert get_token_count(body) <= 100

    @pytest.mark.parametrize("shape", sorted(HOSTILE_PAGES))
    def test_cap_holds_on_hostile_pages(self, shape: str) -> None:
        """10 篇整页内容：每篇守住上限，交付总量有界，文档与标签一个不少"""
        docs = [_doc(n, HOSTILE_PAGES[shape]) for n in range(10)]

        sources, text = format_documents_with_metadata(docs, max_content_tokens=_SOURCE_CAP)

        assert len(sources) == 10
        assert all(f"【{n + 1}】 URL: https://example.com/{n}" in text for n in range(10))
        # decode 再编码不一定逐 token 往返，给上限留 25 token 的余量
        bodies = [part for part in text.split("\n\n") if part and not part.startswith("【")]
        assert all(get_token_count(body) <= _SOURCE_CAP + 25 for body in bodies)
        assert get_token_count(text) <= _TEN_SOURCES_CAP
