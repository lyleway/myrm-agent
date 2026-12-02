"""The bridged query: a Chinese request with every term of the lexicon translated at once, and the lexicon behind it."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from myrm_agent_harness.agent.meta_tools.skills.search.config_loader import ConfigLoader, SearchConfig
from myrm_agent_harness.agent.meta_tools.skills.search.engine import SkillSearchEngine
from myrm_agent_harness.agent.meta_tools.skills.search.query_expansion import QueryExpander
from myrm_agent_harness.agent.meta_tools.skills.search.synonym_expander import SynonymExpander
from myrm_agent_harness.backends.skills.types import SkillMetadata

_CJK = re.compile(r"[\u4e00-\u9fff]")


def _expander(tmp_path: Path, body: str) -> SynonymExpander:
    config = tmp_path / "synonyms.yaml"
    config.write_text(body, encoding="utf-8")
    return SynonymExpander(config_path=config)


@pytest.fixture
def shop(tmp_path: Path) -> SynonymExpander:
    return _expander(
        tmp_path,
        "chinese:\n"
        "  订单: [订单, order]\n"
        "  客户: [客户, customer client, customer]\n"
        "  数据库: [数据库, database]\n"
        "  数据库查询: [数据库查询, lookup]\n"
        "generic:\n"
        "  查询: [查询, search, query]\n",
    )


class TestBridge:
    def test_every_term_of_the_request_is_translated_at_once(self, shop: SynonymExpander) -> None:
        assert shop.bridge("查看客户的订单") == "查看 customer client customers clients 的 order orders"

    def test_the_longest_term_at_a_position_wins(self, shop: SynonymExpander) -> None:
        assert shop.bridge("数据库查询") == "lookup lookups"
        assert shop.bridge("数据库") == "database databases"

    def test_text_that_is_no_term_stays_as_written_and_ascii_words_stay_put(self, shop: SynonymExpander) -> None:
        assert shop.bridge("请给VIP客户开通") == "请给VIP customer client customers clients 开通"

    def test_a_generic_word_is_left_out(self, shop: SynonymExpander) -> None:
        assert shop.bridge("查询订单") == "查询 order orders"

    @pytest.mark.parametrize("query", ["你好", "list the orders", "", "   "])
    def test_a_query_with_no_term_has_no_bridge(self, shop: SynonymExpander, query: str) -> None:
        assert shop.bridge(query) is None

    def test_an_empty_lexicon_has_no_bridge(self, tmp_path: Path) -> None:
        assert _expander(tmp_path, "english:\n  a: [b]\n").bridge("订单") is None

    def test_a_one_character_key_is_never_a_term(self, tmp_path: Path) -> None:
        expander = _expander(tmp_path, "chinese:\n  表: [表, table]\n")
        assert expander.bridge("这张表") is None

    def test_an_entry_with_no_english_synonym_is_no_term(self, tmp_path: Path) -> None:
        expander = _expander(tmp_path, "chinese:\n  订单: [订单, 单子]\n")
        assert expander.bridge("订单") is None

    @pytest.mark.parametrize(
        ("phrase", "bridged"),
        [
            ("invoice bill billing", "invoice bill billing invoices bills"),
            ("category", "category categories"),
            ("key", "key keys"),
            ("box", "box boxes"),
            ("address", "address"),
            ("sql", "sql sqls"),
            ("billing", "billing"),
            ("watch", "watch watches"),
            ("quota", "quota quotas"),
            ("café", "café"),
        ],
    )
    def test_the_plural_of_each_word_follows_the_phrase(self, tmp_path: Path, phrase: str, bridged: str) -> None:
        expander = _expander(tmp_path, f"chinese:\n  词条: [词条, {phrase}]\n")
        assert expander.bridge("词条") == bridged


class TestExpand:
    def test_the_bridged_query_follows_the_query_and_comes_before_the_single_term_variants(
        self, shop: SynonymExpander
    ) -> None:
        variants = shop.expand("查询订单")
        assert variants[:2] == ["查询订单", "查询 order orders"]
        assert "查询order" in variants
        assert "search订单" in variants  # a generic word still gives its own variant

    def test_a_query_without_a_term_expands_as_before(self, shop: SynonymExpander) -> None:
        assert shop.expand("list the orders") == ["list the orders"]

    def test_the_variants_stay_within_the_cap(self) -> None:
        assert len(SynonymExpander().expand("查询数据库里的用户邮件消息")) <= 5

    def test_a_request_in_the_multilingual_format_is_not_bridged(self) -> None:
        assert QueryExpander().expand("日程/calendar event") == ["日程/calendar event"]


class TestEngine:
    @staticmethod
    def _skills() -> list[SkillMetadata]:
        return [
            SkillMetadata(name="mcp_billing_skill", description="Create invoices and refund payments."),
            SkillMetadata(name="mcp_calendar_skill", description="Schedule calendar events and meetings."),
            SkillMetadata(name="mcp_repo_skill", description="Open issues and merge pull requests."),
        ]

    def test_a_chinese_request_reaches_the_english_skill(self) -> None:
        engine = SkillSearchEngine(self._skills())
        assert engine.search_bm25("取消这个日程", top_k=3)[0].name == "mcp_calendar_skill"
        assert engine.search_bm25("给这笔付款办理退款", top_k=3)[0].name == "mcp_billing_skill"
        assert engine.search_bm25("合并这个拉取请求", top_k=3)[0].name == "mcp_repo_skill"

    def test_without_query_expansion_the_same_request_finds_nothing(self) -> None:
        engine = SkillSearchEngine(self._skills(), enable_query_expansion=False)
        assert engine.search_bm25("取消这个日程", top_k=3) == []

    def test_a_request_nobody_serves_finds_nothing(self) -> None:
        engine = SkillSearchEngine(self._skills())
        assert engine.search_bm25("播放一首轻音乐", top_k=3) == []


class TestShippedLexicon:
    @pytest.fixture
    def config(self) -> SearchConfig:
        return ConfigLoader.load_synonyms()

    def test_every_chinese_term_can_bridge(self, config: SearchConfig) -> None:
        for term, synonyms in config["chinese"].items():
            assert len(term) > 1, term
            assert any(not _CJK.search(synonym) for synonym in synonyms), term

    def test_no_term_is_both_translated_and_generic(self, config: SearchConfig) -> None:
        assert not set(config["chinese"]) & set(config["generic"])

    def test_the_lexicon_is_not_tiny(self, config: SearchConfig) -> None:
        assert len(config["chinese"]) >= 250

    def test_a_generic_word_is_never_bridged_alone(self, config: SearchConfig) -> None:
        expander = SynonymExpander()
        for term in config["generic"]:
            assert expander.bridge(term) is None, term

    @pytest.mark.parametrize(
        ("request_text", "english"),
        [
            ("创建一个日程", {"calendar", "event"}),
            ("查看最近的订单", {"order"}),
            ("把文件分享给同事", {"share", "file"}),
            ("新建一个开发分支", {"branch"}),
            ("列出所有的数据表", {"table"}),
            ("查询账户余额", {"account", "balance"}),
        ],
    )
    def test_everyday_requests_are_translated(self, request_text: str, english: set[str]) -> None:
        bridged = SynonymExpander().bridge(request_text)
        assert bridged is not None
        assert english <= set(bridged.split())
