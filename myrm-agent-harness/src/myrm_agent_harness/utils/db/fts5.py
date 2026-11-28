"""FTS5 Utilities

Provides the sanitization that turns user input into a valid SQLite FTS5
MATCH expression, the in-place swap of an FTS5 table to another tokenizer and
the conversion of an FTS5 bm25 rank into a relevance score.

[INPUT]
- sqlite3.Connection (POS: open connection for the tokenizer swap)
- str (POS: table name, query string)

[OUTPUT]
- sanitize_fts5_query: Sanitize user input into a valid FTS5 MATCH expression (a term FTS5 cannot read as a word is quoted, a boolean operator stays only between two operands); empty when nothing searchable is left.
- validate_fts5_identifier: Table or column name guard for SQL built from names.
- fts5_swap_tokenizer: Re-create an FTS5 table with another tokenizer in one transaction, keeping every stored row; a failed swap leaves the table as it was.
- relevance_from_rank: FTS5 bm25 rank turned into a relevance score in [0, 1) where a higher score is a better match.

[POS]
Leaf FTS5 utility module in the unified SQLite hardening factory: the single place that
reads an FTS5 rank as relevance so every consumer orders matches the same way. Index health
(integrity check, rebuild, auto-heal) lives in ``fts5_health.py``.
"""

from __future__ import annotations

import logging
import re
import sqlite3

logger = logging.getLogger(__name__)

# FTS5 reads only these characters as an unquoted word: any non-ASCII character, ASCII letters and digits, "_" and the
# substitute character (https://sqlite.org/fts5.html, section 3.1). Every other term has to sit inside double quotes.
_FTS5_WORD = re.compile(r"[0-9A-Za-z_\x1a\u0080-\U0010ffff]+")
_FTS5_OPERATORS = frozenset({"AND", "OR", "NOT"})
# A quoted phrase with its optional prefix star, or a run of anything else that is not whitespace.
_FTS5_PIECE = re.compile(r'"[^"]*"\*?|[^\s"]+')


def _quoted_unless_word(piece: str) -> str:
    """``piece`` in a form FTS5 parses; empty for a lone star.

    A word stays. Any other term is quoted, and its prefix star stays outside the quotes.
    """
    word = piece.removesuffix("*")
    if not word.strip("*"):
        return ""
    if word in _FTS5_OPERATORS or not _FTS5_WORD.fullmatch(word):
        return f'"{word}"{piece[len(word) :]}'
    return piece


def _ensure_parseable(query: str) -> str:
    """Quote or drop every piece of an already sanitized ``query`` that FTS5 cannot parse.

    The sanitizing steps remove most special characters, yet a term such as ``don't`` or ``world.`` is still a syntax
    error, and a boolean operator can end up beside another operator or at either end of the query. Pieces that parse and
    the whitespace between pieces are left as they are.
    """
    out: list[str] = []
    cursor = 0
    has_operand = False
    operator_at: int | None = None  # where in ``out`` an operator waits for its right operand
    for match in _FTS5_PIECE.finditer(query):
        if gap := query[cursor : match.start()]:
            out.append(gap)
        cursor = match.end()
        piece = match.group()
        if piece in _FTS5_OPERATORS:
            if has_operand and operator_at is None:
                operator_at = len(out)
                out.append(piece)
            continue
        if piece[0] != '"':
            piece = _quoted_unless_word(piece)
            if not piece:
                continue
        # FTS5 reads two touching quoted pieces as one phrase that holds a literal quote.
        if piece[0] == '"' and out and out[-1].endswith('"'):
            out.append(" ")
        out.append(piece)
        has_operand, operator_at = True, None
    if operator_at is not None:
        del out[operator_at:]
    return "".join(out).strip()


def sanitize_fts5_query(query: str) -> str:
    """Sanitize user input into a valid FTS5 MATCH expression.

    FTS5 has its own query syntax where characters like `+`, `*`, `(`, `)`,
    `{`, `}`, `"`, `^` and bare boolean operators (`AND`, `OR`, `NOT`) have
    special meaning. Passing raw user input directly to MATCH can cause
    `sqlite3.OperationalError`.

    Strategy:
    - Preserve properly paired quoted phrases (`"exact phrase"`)
    - Strip unmatched FTS5-special characters that would cause errors
    - Wrap unquoted hyphenated and dotted terms in quotes so FTS5
      matches them as exact phrases instead of splitting on the
      hyphen/dot (e.g. `chat-send`, `P2.2`, `my-app.config.ts`)
    - Quote every other term FTS5 would not read as a word (`don't`,
      `world.`, `` `code` ``) and keep `AND`/`OR`/`NOT` only between two
      operands, so a non-empty result always parses

    A quoted term is a literal phrase: a trigram table finds `world.` only in
    text that holds the dot, a unicode61 table also finds the word without it.

    The result is an FTS5 expression, not the text that was typed (`C++`
    becomes `C`, `it's` becomes `"it's"`), so a caller that falls back to a
    substring scan reads the typed text and not this result.
    """
    if not query:
        return ""

    # Step 0: Strip NULL bytes and control characters that crash FTS5
    query = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", query)

    # Step 1: Extract balanced double-quoted phrases and protect them
    _quoted_parts: list[str] = []

    def _preserve_quoted(m: re.Match[str]) -> str:
        _quoted_parts.append(m.group(0))
        return f"\x00Q{len(_quoted_parts) - 1}\x00"

    sanitized = re.sub(r'"[^"]*"', _preserve_quoted, query)

    # Step 2: Strip remaining (unmatched) FTS5-special characters
    sanitized = re.sub(r"[+{}()\"\^<>/\\:~#@!$%&=?;,\[\]|]", " ", sanitized)

    # Step 3: Collapse repeated * (e.g. "***") into a single one,
    # and remove leading * (prefix-only needs at least one char before *)
    sanitized = re.sub(r"\*+", "*", sanitized)
    sanitized = re.sub(r"(^|\s)\*", r"\1", sanitized)

    # Step 4: Remove dangling boolean operators at start/end that would
    # cause syntax errors (e.g. "hello AND" or "OR world").
    # Loop until stable to handle "AND OR NOT" -> "OR NOT" -> "NOT" -> "".
    prev = None
    while sanitized != prev:
        prev = sanitized
        sanitized = re.sub(r"(?i)^(AND|OR|NOT)\b\s*", "", sanitized.strip())
        sanitized = re.sub(r"(?i)\s+(AND|OR|NOT)\s*$", "", sanitized.strip())

    # Step 5: Wrap unquoted dotted and/or hyphenated terms in double
    # quotes. FTS5's tokenizer splits on dots and hyphens, turning
    # `chat-send` into `chat AND send` and `P2.2` into `p2 AND 2`.
    # Quoting preserves phrase semantics.
    sanitized = re.sub(r"\b(\w+(?:[.-]\w+)+)\b", r'"\1"', sanitized)

    # Step 5b: Remove hyphens outside of quoted compound terms.
    # FTS5 treats `-word` as column selector → error. Also strip
    # standalone dashes (e.g. `---`, `hello---world`).
    # Protect Step-5 quoted phrases first, then clean unquoted hyphens.
    _step5_quotes: list[str] = []

    def _protect_step5(m: re.Match[str]) -> str:
        _step5_quotes.append(m.group(0))
        return f"\x01P{len(_step5_quotes) - 1}\x01"

    sanitized = re.sub(r'"[^"]*"', _protect_step5, sanitized)
    sanitized = re.sub(r"-+", " ", sanitized)
    for i, q in enumerate(_step5_quotes):
        sanitized = sanitized.replace(f"\x01P{i}\x01", q)

    # Step 5c: Remove NEAR operator when used outside quotes
    sanitized = re.sub(r"\bNEAR\b", " ", sanitized)

    # Step 6: Restore preserved quoted phrases
    for i, quoted in enumerate(_quoted_parts):
        sanitized = sanitized.replace(f"\x00Q{i}\x00", quoted)

    # Step 7: Quote or drop what FTS5 still cannot parse
    return _ensure_parseable(sanitized)


# ---------------------------------------------------------------------------
# CJK FTS5 Query Planner (Strict & Relaxed Two-Tier Fallback)
# ---------------------------------------------------------------------------


class CjkFtsQueryPlanner:
    """Industrial deterministic query planner for SQLite FTS5 supporting CJK and ASCII.

    Provides two-tier query plans without external C-extensions:
    - strict: combines CJK bigrams, unigrams, and ASCII keywords via AND conjunction.
    - relaxed: drops 2-character CJK bigrams to allow unigram/out-of-order recall.
    - trigram_safe: wraps short tokens (<3 chars) or delegates safely for trigram tables.
    """

    @staticmethod
    def plan_query_tiers(query: str) -> list[tuple[str, bool]]:
        """Generate (match_query_string, is_relaxed) plan tiers for FTS5 MATCH execution.

        Returns:
            List of tuples (fts5_match_query, is_relaxed).
            Strict tier has is_relaxed=False, relaxed tier has is_relaxed=True.
        """
        from myrm_agent_harness.toolkits.retriever.cjk_tokenizer import (
            build_cjk_query_token_tiers,
        )

        safe_input = sanitize_fts5_query(query)
        if not safe_input:
            return []

        tiers = build_cjk_query_token_tiers(safe_input)
        if not tiers:
            return [(safe_input, False)]

        plans: list[tuple[str, bool]] = []
        for idx, token_list in enumerate(tiers):
            if not token_list:
                continue
            # Double-quote tokens to escape SQLite operators and protect phrases
            safe_tokens = [f'"{t}"' for t in token_list if t.strip()]
            if safe_tokens:
                match_str = " AND ".join(safe_tokens)
                is_relaxed = idx > 0
                plans.append((match_str, is_relaxed))

        return plans or [(safe_input, False)]


# ---------------------------------------------------------------------------
# FTS5 Identifier Guard
# ---------------------------------------------------------------------------


_VALID_TABLE_RE = re.compile(r"[a-zA-Z_]\w*")


def validate_fts5_identifier(name: str) -> str:
    """Guard against SQL injection in table and column name parameters."""
    if not _VALID_TABLE_RE.fullmatch(name):
        raise ValueError(f"Invalid FTS5 table name: {name!r}")
    return name


# ---------------------------------------------------------------------------
# FTS5 Tokenizer Swap
# ---------------------------------------------------------------------------

_TOKENIZE_CLAUSE_RE = re.compile(r"""tokenize\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)
_VALID_TOKENIZER_RE = re.compile(r"[a-zA-Z0-9_ ]+")


def _normalize_tokenizer(tokenizer: str) -> str:
    return " ".join(tokenizer.lower().split())


def _declared_tokenizer(conn: sqlite3.Connection, table: str) -> str | None:
    """Tokenizer ``table`` was created with; None when the table does not exist."""
    rows = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchall()
    if not rows:
        return None
    match = _TOKENIZE_CLAUSE_RE.search(rows[0][0] or "")
    # FTS5 uses ``unicode61`` when the declaration names no tokenizer.
    return _normalize_tokenizer((match.group(1) or match.group(2)) if match else "unicode61")


def _tokenizer_to_replace(conn: sqlite3.Connection, table: str, wanted: str) -> str | None:
    """The tokenizer ``table`` uses when it exists and is not ``wanted``; None when there is nothing to swap."""
    declared = _declared_tokenizer(conn, table)
    return None if declared is None or declared == wanted else declared


def fts5_swap_tokenizer(conn: sqlite3.Connection, table: str, columns: tuple[str, ...], tokenizer: str) -> bool:
    """Re-create the FTS5 ``table`` of the main database with ``tokenizer``, keeping every stored row and rowid.

    The tokenizer is fixed when an FTS5 table is created, and the stored text is the only input the new
    table needs, so the rows are copied and re-indexed here instead of being produced again by whatever
    first wrote them (a vision-model caption, an LLM-compiled page). Returns True when the table was swapped
    and False when it already uses ``tokenizer``, does not exist in the main database, or the swap failed.

    The swap is one transaction that takes the write lock before it looks again at the table, so a second
    connection that starts the same swap waits and then finds it done. A failure of any kind, including a
    full disk, which makes SQLite undo the transaction on its own, is logged and leaves the table as it was,
    working with its old tokenizer.

    Only for tables declared as plain ``columns`` plus ``tokenize`` (no ``UNINDEXED`` columns, ``content=``
    or ``prefix=`` options): the table is declared again from ``columns`` and ``tokenizer`` alone. Call it
    outside a transaction, so the caller's own writes are committed first and not with the swap; a call inside
    one raises ``ValueError``, as does a bad ``table``, column or ``tokenizer`` name.
    """
    table = validate_fts5_identifier(table)
    columns = tuple(validate_fts5_identifier(column) for column in columns)
    if not _VALID_TOKENIZER_RE.fullmatch(tokenizer):
        raise ValueError(f"Invalid FTS5 tokenizer: {tokenizer!r}")
    if conn.in_transaction:
        raise ValueError("fts5_swap_tokenizer must be called outside a transaction")
    wanted = _normalize_tokenizer(tokenizer)
    column_list = ", ".join(columns)
    staging = f"{table}_retokenize"
    try:
        # An up-to-date table, the usual case, is found without taking any lock.
        if _tokenizer_to_replace(conn, table, wanted) is None:
            return False
        conn.execute("BEGIN IMMEDIATE")
        declared = _tokenizer_to_replace(conn, table, wanted)
        if declared is None:
            conn.execute("ROLLBACK")
            return False
        conn.execute(f'CREATE VIRTUAL TABLE {staging} USING fts5({column_list}, tokenize="{tokenizer}")')
        conn.execute(f"INSERT INTO {staging}(rowid, {column_list}) SELECT rowid, {column_list} FROM {table}")
        conn.execute(f"DROP TABLE {table}")
        conn.execute(f"ALTER TABLE {staging} RENAME TO {table}")
        conn.execute("COMMIT")
    except sqlite3.DatabaseError as exc:
        logger.warning("FTS5 tokenizer swap failed for %s, kept the table as it was: %s", table, exc)
        if conn.in_transaction:  # a full disk has already made SQLite undo the transaction
            conn.execute("ROLLBACK")
        return False
    logger.info("FTS5 table %s now uses the %r tokenizer (was %r)", table, tokenizer, declared)
    return True


# ---------------------------------------------------------------------------
# FTS5 Rank -> Relevance
# ---------------------------------------------------------------------------


def relevance_from_rank(rank: float) -> float:
    """Turn an FTS5 bm25 ``rank`` into a relevance score in [0, 1): the stronger the match, the nearer to 1.

    FTS5 ranks a better match with a lower, negative number, so the score grows with the rank's magnitude.
    """
    magnitude = abs(rank)
    return magnitude / (magnitude + 1.0)
