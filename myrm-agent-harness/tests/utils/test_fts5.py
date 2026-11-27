"""FTS5 helpers: query sanitizing and rank relevance."""

from __future__ import annotations

import random
import sqlite3
from contextlib import closing

import pytest

from myrm_agent_harness.utils.db.fts5 import relevance_from_rank, sanitize_fts5_query, validate_fts5_identifier


def test_sanitize_fts5_query_strips_dangerous_chars() -> None:
    assert sanitize_fts5_query("hello +world") == "hello  world"
    assert sanitize_fts5_query("error {code}") == "error  code"
    assert sanitize_fts5_query("function(arg)") == "function arg"
    assert sanitize_fts5_query('unmatched"quote') == "unmatched quote"
    assert sanitize_fts5_query("start ^end") == "start  end"


def test_sanitize_fts5_preserves_quoted_phrases() -> None:
    assert sanitize_fts5_query('find "exact phrase here"') == 'find "exact phrase here"'
    assert sanitize_fts5_query('"phrase 1" AND "phrase 2"') == '"phrase 1" AND "phrase 2"'


def test_sanitize_fts5_quotes_hyphenated_terms() -> None:
    assert sanitize_fts5_query("npm-install") == '"npm-install"'
    assert sanitize_fts5_query("run my-script-name now") == 'run "my-script-name" now'
    assert sanitize_fts5_query('already "quoted-term"') == 'already "quoted-term"'


def test_sanitize_fts5_quotes_dotted_terms() -> None:
    assert sanitize_fts5_query("app.config.ts") == '"app.config.ts"'
    assert sanitize_fts5_query("version P2.2") == 'version "P2.2"'


def test_sanitize_fts5_handles_asterisks() -> None:
    assert sanitize_fts5_query("prefix*") == "prefix*"
    assert sanitize_fts5_query("prefix***") == "prefix*"
    assert sanitize_fts5_query("*suffix") == "suffix"
    assert sanitize_fts5_query(" * suffix") == "suffix"


def test_sanitize_fts5_removes_dangling_booleans() -> None:
    assert sanitize_fts5_query("AND hello") == "hello"
    assert sanitize_fts5_query("hello OR") == "hello"
    assert sanitize_fts5_query("NOT") == ""
    assert sanitize_fts5_query("valid AND query") == "valid AND query"


def test_sanitize_fts5_strips_angle_brackets_and_slashes() -> None:
    result = sanitize_fts5_query("<script>alert(1)</script>")
    assert "<" not in result
    assert ">" not in result
    assert "/" not in result

    result2 = sanitize_fts5_query("hello <b>world</b>")
    assert "<" not in result2
    assert ">" not in result2


def test_sanitize_fts5_strips_colons_and_special_punctuation() -> None:
    result = sanitize_fts5_query("column:value")
    assert ":" not in result

    result2 = sanitize_fts5_query("C:\\Users\\test")
    assert "\\" not in result2


def test_sanitize_fts5_handles_all_boolean_operators() -> None:
    assert sanitize_fts5_query("AND OR NOT") == ""
    assert sanitize_fts5_query("AND") == ""
    assert sanitize_fts5_query("OR") == ""


def test_sanitize_fts5_empty_and_whitespace() -> None:
    assert sanitize_fts5_query("") == ""
    assert sanitize_fts5_query("   ") == ""


def test_sanitize_fts5_strips_hyphens_preserves_compounds() -> None:
    assert sanitize_fts5_query("-negative") == "negative"
    assert sanitize_fts5_query("hello -world") == "hello  world"
    assert sanitize_fts5_query("---") == ""
    assert sanitize_fts5_query("-") == ""
    assert sanitize_fts5_query("hello---world") == "hello world"
    assert sanitize_fts5_query("chat-send") == '"chat-send"'
    assert sanitize_fts5_query("npm-install") == '"npm-install"'


def test_sanitize_fts5_strips_brackets_pipe_null() -> None:
    result = sanitize_fts5_query("[bracket]")
    assert "[" not in result
    assert "]" not in result
    result2 = sanitize_fts5_query("|pipe")
    assert "|" not in result2
    result3 = sanitize_fts5_query("\x00null")
    assert "\x00" not in result3


def test_sanitize_fts5_strips_near_operator() -> None:
    result = sanitize_fts5_query("NEAR")
    assert result == ""
    result2 = sanitize_fts5_query("hello NEAR world")
    assert "NEAR" not in result2


def test_sanitize_fts5_quotes_pieces_fts5_does_not_read_as_a_word() -> None:
    assert sanitize_fts5_query("don't") == '"don\'t"'
    assert sanitize_fts5_query("see `code` here") == 'see "`code`" here'
    assert sanitize_fts5_query("hello world.") == 'hello "world."'
    assert sanitize_fts5_query("e.g.") == '"e.g" "."'
    assert sanitize_fts5_query("你好.") == '"你好."'
    assert sanitize_fts5_query("foo*bar") == '"foo*bar"'


def test_sanitize_fts5_keeps_a_prefix_star_after_a_quoted_word() -> None:
    assert sanitize_fts5_query("chat-sen*") == '"chat-sen"*'
    assert sanitize_fts5_query("it's*") == '"it\'s"*'


def test_sanitize_fts5_separates_quoted_pieces_that_touch() -> None:
    """FTS5 reads two touching quoted pieces as one phrase that holds a literal quote."""
    assert sanitize_fts5_query('"a""b"') == '"a" "b"'


def test_sanitize_fts5_keeps_a_boolean_operator_only_between_two_operands() -> None:
    assert sanitize_fts5_query("a AND AND b").split() == ["a", "AND", "b"]
    assert sanitize_fts5_query("a AND NEAR") == "a"
    assert sanitize_fts5_query("a NOT b") == "a NOT b"
    assert sanitize_fts5_query("a-*") == "a"


# ---------------------------------------------------------------------------
# Output contract: FTS5 reads whatever the sanitizer returns
# ---------------------------------------------------------------------------

_TOKENIZERS = ("unicode61", "porter unicode61", "trigram")
_EVERYDAY_QUERIES = (
    "don't",
    "it's what's",
    "John's I'm we're",
    "e.g.",
    "i.e. etc.",
    "Inc.",
    "hello world.",
    "wait...",
    "v2.0.",
    "node.js,",
    "'quoted'",
    "`code`",
    "C++",
    "a, b",
    "$100",
    "50%",
    "#tag @user",
    "https://example.com/a?b=c",
    "src/app/page.tsx",
    "key=value",
    "foo: bar",
    "(draft)",
    "[todo]",
    "what?! really",
    "你好.",
    "你好，世界",
    "emoji 🙂.",
)
_SYNTAX_EDGE_QUERIES = (
    "AND",
    "OR OR",
    "a AND AND b",
    "a OR NOT",
    "a AND NEAR",
    "x NEAR/3 y",
    "NOT NOT a",
    "AND*",
    "*AND",
    "*",
    "**",
    "a * b",
    "a-*",
    "foo*bar",
    "foo**",
    "chat-sen*",
    '"phrase"*',
    '"a""b"',
    '"" a',
    '"unclosed',
    'a"b"c',
    "-",
    "--x--",
    "a - b",
    "col:val",
    "{x} [y] a|b",
    "\x00x\x01y\ttab\nnl",
)
_FUZZ_PIECES = (
    *("a", "foo", "你好", "é", "🙂", "_", "7", "x.y", "a-b", "AND", "OR", "NOT", "NEAR", "near"),
    *("'", "`", ".", "..", "-", "*", "**", '"', ",", ";", ":", "(", ")", "[", "]", "{", "}"),
    *("+", "^", "/", "\\", "|", "&", "%", "$", "#", "@", "!", "?", "<", ">", "=", "~"),
    *("\x00", "\t", "\n", " ", " "),
)
_FUZZ_CASES = 3000


def _random_query(rng: random.Random) -> str:
    return "".join(rng.choice(_FUZZ_PIECES) for _ in range(rng.randint(1, 14)))


def _rejected_output(conn: sqlite3.Connection, raw: str) -> str:
    """The sanitizer's output for ``raw`` when FTS5 rejects it as a MATCH expression, otherwise empty."""
    output = sanitize_fts5_query(raw)
    if not output:
        return ""
    try:
        conn.execute("SELECT rowid FROM docs WHERE docs MATCH ?", (output,)).fetchall()
    except sqlite3.OperationalError:
        return output
    return ""


@pytest.mark.parametrize("tokenizer", _TOKENIZERS)
def test_the_output_is_always_a_query_fts5_can_parse(tokenizer: str) -> None:
    rng = random.Random(20260116)
    queries = [*_EVERYDAY_QUERIES, *_SYNTAX_EDGE_QUERIES, *(_random_query(rng) for _ in range(_FUZZ_CASES))]

    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute(f"CREATE VIRTUAL TABLE docs USING fts5(body, tokenize='{tokenizer}')")
        rejected = {raw: output for raw in queries if (output := _rejected_output(conn, raw))}

    assert not rejected, (
        f"{len(rejected)} of {len(queries)} outputs are not FTS5 syntax, first: {list(rejected.items())[:5]}"
    )


def test_a_better_fts_rank_scores_higher() -> None:
    ranks = [-0.1, -1.0, -5.0, -20.0]  # FTS5 ranks a better match with a lower, negative number
    scores = [relevance_from_rank(rank) for rank in ranks]

    assert scores == sorted(scores)
    assert len(set(scores)) == len(scores)


def test_the_relevance_score_is_a_fraction_below_one() -> None:
    assert all(0.0 <= relevance_from_rank(rank) < 1.0 for rank in (0.0, -1e-6, -1.0, -1e6))


@pytest.mark.parametrize("name", ["wiki_fts", "_t1", "Col"])
def test_a_plain_identifier_passes_the_guard_unchanged(name: str) -> None:
    assert validate_fts5_identifier(name) == name


@pytest.mark.parametrize("name", ["", "1table", "a b", "t; DROP TABLE x", 'a"b', "main.t"])
def test_an_identifier_that_is_not_a_plain_word_is_refused(name: str) -> None:
    with pytest.raises(ValueError, match="Invalid FTS5 table name"):
        validate_fts5_identifier(name)
