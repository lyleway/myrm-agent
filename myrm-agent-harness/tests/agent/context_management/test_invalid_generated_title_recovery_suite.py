"""Comprehensive unit tests for InvalidGeneratedTitleRecoverySuite.

[INPUT]
- title_recovery types, taxonomy classifier, retry gate, and facade suite.

[OUTPUT]
- Deterministic verification of CoT leak rejection, option menu rejection,
  first-person prose stripping, chat-template control token rejection, first-line-only titles,
  provisional retry delay, and capped deterministic fallback.

[POS]
- Sub-package: tests.agent.context_management
- Module: test_invalid_generated_title_recovery_suite.py
"""

import pytest

from myrm_agent_harness.agent import (
    InvalidGeneratedTitleRecoverySuite as RootExportedSuite,
)
from myrm_agent_harness.agent.context_management import (
    InvalidGeneratedTitleRecoverySuite,
    InvalidTitleReason,
    InvalidTitleTaxonomy,
    ProvisionalTitleRetryGate,
    TitleRecoveryConfig,
    TitleRecoveryVerdict,
)


def test_taxonomy_detects_cot_and_thinking_leaks() -> None:
    """Verifies that reasoning tokens and <think> blocks are strictly classified as invalid."""
    taxonomy = InvalidTitleTaxonomy(TitleRecoveryConfig())

    cot_cases = [
        "<think>The user wants a script to parse logs</think>Log Parser",
        "<thought>Thinking about this...</thought>API Design",
        "Thinking Process: First let's summarize the conversation into a title",
        "Thought: A good title would be Database Optimization",
    ]

    for raw in cot_cases:
        res = taxonomy.validate_and_cleanse(raw)
        assert res.is_valid is False
        assert InvalidTitleReason.COT_LEAK in res.reasons


def test_taxonomy_detects_option_menus() -> None:
    """Verifies that multiple choice and numbered candidate menus are rejected."""
    taxonomy = InvalidTitleTaxonomy(TitleRecoveryConfig())

    menu_cases = [
        "Option 1: User Login\nOption 2: Auth Flow",
        "1. Fix Database Connection\n2. Database Reconnect",
        "Here are three titles: Web Scraping, Parser, Crawler",
        "以下是几个可选标题：1. 性能优化 2. 内存分析",
    ]

    for raw in menu_cases:
        res = taxonomy.validate_and_cleanse(raw)
        assert res.is_valid is False
        assert InvalidTitleReason.OPTION_MENU in res.reasons


def test_taxonomy_cleanses_conversational_prose_and_prefixes() -> None:
    """Verifies that conversational wrappers and label prefixes are cleanly stripped."""
    taxonomy = InvalidTitleTaxonomy(TitleRecoveryConfig(min_length=3, max_length=50))

    # Case 1: Superficial conversational wrapper that can be cleaned to valid title
    res1 = taxonomy.validate_and_cleanse("Title: Python AST Parser")
    assert res1.is_valid is True
    assert res1.cleaned_title == "Python AST Parser"

    res2 = taxonomy.validate_and_cleanse("标题：Docker 部署方案")
    assert res2.is_valid is True
    assert res2.cleaned_title == "Docker 部署方案"

    res3 = taxonomy.validate_and_cleanse("Here is a title: Stripe Webhook Integration")
    assert res3.is_valid is True
    assert res3.cleaned_title == "Stripe Webhook Integration"

    res4 = taxonomy.validate_and_cleanse("“React Virtualized Table”")
    assert res4.is_valid is True
    assert res4.cleaned_title == "React Virtualized Table"


def test_taxonomy_rejects_empty_code_and_garbage() -> None:
    """Verifies that empty strings, pure punctuation, and markdown code wraps are rejected."""
    taxonomy = InvalidTitleTaxonomy(TitleRecoveryConfig(min_length=2))

    assert taxonomy.validate_and_cleanse("").is_valid is False
    assert taxonomy.validate_and_cleanse("   ").is_valid is False
    assert taxonomy.validate_and_cleanse("```python\nprint('hello')\n```").is_valid is False
    assert taxonomy.validate_and_cleanse("!@#$%^&*()_+").is_valid is False


@pytest.mark.parametrize(
    "raw",
    [
        "<|channel|>final<|message|>Fix login bug",
        "<|im_start|>assistant\nFix login bug",
        "<|im_start|>assistant\nFix login bug<|im_end|>",
        "<|open|>response",
        "<｜begin▁of▁sentence｜>Fix login bug",
        "Fix <|im_end|> login bug",
    ],
)
def test_taxonomy_rejects_message_framing_leaked_by_the_model(raw: str) -> None:
    """A control token before or inside the title means the model printed its own framing (half- or full-width)."""
    res = InvalidTitleTaxonomy(TitleRecoveryConfig()).validate_and_cleanse(raw)

    assert res.is_valid is False
    assert res.cleaned_title == ""
    assert InvalidTitleReason.CONTROL_TOKEN in res.reasons


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Fix login bug<|im_end|>", "Fix login bug"),
        ("Fix login bug <｜end▁of▁sentence｜>", "Fix login bug"),
        ("Fix login bug<|endoftext|><|im_end|>\n", "Fix login bug"),
        ('"Fix login bug"<|eot_id|>', "Fix login bug"),
        ("Fix login bug<|im_end|>\n<|im_start|>user\nHi", "Fix login bug"),
    ],
)
def test_taxonomy_drops_end_of_text_tokens_after_the_title(raw: str, expected: str) -> None:
    """Tokens an endpoint appends after a finished answer are removed; the title before them is kept."""
    res = InvalidTitleTaxonomy(TitleRecoveryConfig()).validate_and_cleanse(raw)

    assert res.is_valid is True
    assert res.cleaned_title == expected


def test_taxonomy_rejects_an_answer_that_is_only_control_tokens() -> None:
    """Nothing is left of `<|im_end|>` once it is dropped, so there is no title."""
    res = InvalidTitleTaxonomy(TitleRecoveryConfig()).validate_and_cleanse("<|im_end|>")

    assert res.is_valid is False
    assert res.cleaned_title == ""


def test_taxonomy_accepts_title_without_control_tokens() -> None:
    """Angle brackets and pipes that do not form a control token stay valid."""
    taxonomy = InvalidTitleTaxonomy(TitleRecoveryConfig())

    for raw in ("Fix login bug", "Compare a<b | c>d in SQL", "Use || and && in bash"):
        res = taxonomy.validate_and_cleanse(raw)
        assert res.is_valid is True, raw
        assert res.cleaned_title == raw


def test_taxonomy_keeps_a_control_token_the_user_wrote() -> None:
    """Repeating a token that occurs in the text the model was shown is not a leak; any other token still is."""
    taxonomy = InvalidTitleTaxonomy(TitleRecoveryConfig())
    shown = "What does <|im_start|> mean in ChatML?"

    kept = taxonomy.validate_and_cleanse("Explain <|im_start|> token", source_text=shown)
    assert kept.is_valid is True
    assert kept.cleaned_title == "Explain <|im_start|> token"

    trailing = taxonomy.validate_and_cleanse("Explain <|im_start|>", source_text=shown)
    assert trailing.is_valid is True
    assert trailing.cleaned_title == "Explain <|im_start|>"

    foreign = taxonomy.validate_and_cleanse("Explain <|im_end|> token", source_text=shown)
    assert foreign.is_valid is False
    assert InvalidTitleReason.CONTROL_TOKEN in foreign.reasons

    partly_foreign = taxonomy.validate_and_cleanse("<|im_start|> then <|im_end|> tokens", source_text=shown)
    assert partly_foreign.is_valid is False
    assert InvalidTitleReason.CONTROL_TOKEN in partly_foreign.reasons


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Fix login bug\nThe user asks about login", "Fix login bug"),
        ("修复登录问题\n\n说明：用户在问登录", "修复登录问题"),
        ("Fix login\nbug", "Fix login"),
        ("Fix login bug\r\nThe user asks about login", "Fix login bug"),
        ("Title:\nFix login bug", "Fix login bug"),
        ("Here is a title:\nFix login bug", "Fix login bug"),
        ('"Fix login bug"\nBecause the user asked about login', "Fix login bug"),
    ],
)
def test_taxonomy_takes_only_the_first_line(raw: str, expected: str) -> None:
    """Lines after the title are the model explaining itself; lead-in lines are stripped, not taken as the title."""
    res = InvalidTitleTaxonomy(TitleRecoveryConfig()).validate_and_cleanse(raw)

    assert res.is_valid is True
    assert res.cleaned_title == expected


def test_taxonomy_still_rejects_whole_answer_defects_before_taking_the_first_line() -> None:
    """A menu or fence announced on the first line invalidates the answer instead of becoming the title."""
    taxonomy = InvalidTitleTaxonomy(TitleRecoveryConfig())

    menu = taxonomy.validate_and_cleanse("Here are some titles:\nFix login bug")
    assert menu.is_valid is False
    assert InvalidTitleReason.OPTION_MENU in menu.reasons

    zh_menu = taxonomy.validate_and_cleanse("以下是几个可选标题：\n修复登录问题")
    assert zh_menu.is_valid is False
    assert InvalidTitleReason.OPTION_MENU in zh_menu.reasons

    fenced = taxonomy.validate_and_cleanse("Fix login bug\n```python\nprint(1)\n```")
    assert fenced.is_valid is False
    assert InvalidTitleReason.CODE_BLOCK_WRAP in fenced.reasons


def test_provisional_retry_gate_defers_leaked_control_token_unless_user_wrote_it() -> None:
    """The gate hands the dialogue snippet to the validator, so a user-written token is accepted and a leak is retried."""
    gate = ProvisionalTitleRetryGate(TitleRecoveryConfig())

    verdict, title, validation = gate.evaluate_title_candidate(
        "leak-session", "<|im_start|>assistant\nFix login bug", "User: How do I fix the login bug?"
    )
    assert verdict == TitleRecoveryVerdict.RETRY_LATER_PROVISIONAL
    assert title == "Untitled Chat"
    assert InvalidTitleReason.CONTROL_TOKEN in validation.reasons

    verdict, title, validation = gate.evaluate_title_candidate(
        "own-token-session", "Explain <|im_start|> token", "User: What does <|im_start|> mean in ChatML?"
    )
    assert verdict == TitleRecoveryVerdict.ACCEPTED_CLEAN
    assert title == "Explain <|im_start|> token"
    assert validation.is_valid is True


def test_provisional_retry_gate_heals_on_subsequent_turn() -> None:
    """Verifies that an initial dirty title is deferred, and heals cleanly on a later exchange."""
    gate = ProvisionalTitleRetryGate(TitleRecoveryConfig(max_recovery_exchanges=3))
    session_id = "test-session-healing-001"
    fallback_content = "User: How do I configure Nginx for WebSocket proxying?"

    # Turn 1: Model outputs CoT leak -> Rejected, deferred as provisional, not finalized
    verdict1, title1, val1 = gate.evaluate_title_candidate(
        session_id=session_id,
        raw_candidate="<think>Need to generate title</think>Nginx Config",
        fallback_content=fallback_content,
    )
    assert verdict1 == TitleRecoveryVerdict.RETRY_LATER_PROVISIONAL
    assert title1 == "Untitled Chat"
    assert val1.is_valid is False

    state1 = gate.get_state(session_id)
    assert state1 is not None
    assert state1.exchange_count == 1
    assert state1.is_finalized is False

    # Turn 2: Subsequent assistant exchange outputs clean title -> Heals and finalizes!
    verdict2, title2, val2 = gate.evaluate_title_candidate(
        session_id=session_id,
        raw_candidate="Nginx WebSocket Proxy",
        fallback_content=fallback_content,
    )
    assert verdict2 == TitleRecoveryVerdict.ACCEPTED_CLEAN
    assert title2 == "Nginx WebSocket Proxy"
    assert val2.is_valid is True

    state2 = gate.get_state(session_id)
    assert state2 is not None
    assert state2.exchange_count == 1
    assert state2.is_finalized is True
    assert state2.current_title == "Nginx WebSocket Proxy"


def test_provisional_retry_gate_caps_out_to_deterministic_fallback() -> None:
    """Verifies that hitting max recovery exchanges triggers deterministic fallback and finalizes."""
    gate = ProvisionalTitleRetryGate(TitleRecoveryConfig(max_recovery_exchanges=2, fallback_preview_length=20))
    session_id = "test-session-fallback-002"
    fallback_content = "User: Optimize Postgres query latency for partitioned tables"

    # Turn 1: Invalid menu format -> Retry later
    v1, t1, _ = gate.evaluate_title_candidate(session_id, "1. Option A\n2. Option B", fallback_content)
    assert v1 == TitleRecoveryVerdict.RETRY_LATER_PROVISIONAL
    assert t1 == "Untitled Chat"

    # Turn 2: Exchange cap (2) reached with another invalid candidate -> Fallback finalized
    v2, t2, _ = gate.evaluate_title_candidate(session_id, "Option 1: Fast Query", fallback_content)
    assert v2 == TitleRecoveryVerdict.FALLBACK_FINALIZED
    assert "Optimize Postgres" in t2
    assert t2.endswith("...")

    state = gate.get_state(session_id)
    assert state is not None
    assert state.is_finalized is True
    assert state.exchange_count == 2


def test_suite_facade_and_root_exports() -> None:
    """Verifies facade operations and root level lazy export integrity."""
    suite = InvalidGeneratedTitleRecoverySuite()

    assert suite.is_valid_title("GraphQL Schema Migration") is True
    assert suite.is_valid_title("<think>bad title</think>") is False
    assert suite.is_valid_title("<|im_start|>assistant\nFix login bug") is False
    assert suite.is_valid_title("Fix login bug<|im_end|>") is True
    assert suite.is_valid_title("Explain <|im_end|> token", source_text="what is <|im_end|>?") is True
    assert suite.validate_title("Explain <|im_end|> token").is_valid is False

    fallback = suite.generate_fallback("User: Build a compiler for ToyLang")
    assert "Build a compiler" in fallback

    # Verify root exported suite
    assert RootExportedSuite is InvalidGeneratedTitleRecoverySuite
    inst = RootExportedSuite()
    assert isinstance(inst, InvalidGeneratedTitleRecoverySuite)
    assert inst.taxonomy is not None
    assert inst.gate is not None
