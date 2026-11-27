"""The fixture corpora keep the properties the retrieval gates rely on.

A gate over questions that a page could answer by accident, or over questions copied from a page, would pass for
the wrong reason; these tests pin what makes each question family test what its name says.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing

import pytest

from myrm_agent_harness.toolkits.wiki.retrieval.tokenizer import FTS_TOKENIZER, extract_query_terms

from .corpus import build_pages, build_queries
from .corpus_types import Family, FixtureQuery, Kind, Lang, Split

# The agreed fixture size: a corpus of at most this many pages and at most this many questions per language.
_MAX_PAGES = 150
_MAX_QUERIES = 200
_FAMILIES = tuple(Family)

Occurring = Callable[[set[str]], set[str]]


def _distinctive_terms(text: str, lang: Lang) -> set[str]:
    """The terms of ``text`` that identify content: whole words in English, bigrams in Chinese.

    A Chinese character on its own occurs in nearly every page, so only a pair of characters can tell a page
    from another.
    """
    terms = extract_query_terms(text)
    return terms if lang is Lang.EN else {term for term in terms if len(term) == 2}


@pytest.fixture(params=list(Lang))
def lang(request: pytest.FixtureRequest) -> Lang:
    return Lang(request.param)


@pytest.fixture
def occurring(lang: Lang) -> Iterator[Occurring]:
    """Tell which of some terms occur in a page of the corpus, as the index matches them.

    English words are matched through the index's own stemmer, so ``schedule`` occurs in a page that says
    ``scheduler``; Chinese bigrams are matched as they are.
    """
    bodies = [page.body for page in build_pages(lang)]
    if lang is Lang.ZH:
        in_corpus = set().union(*(_distinctive_terms(body, lang) for body in bodies))
        yield lambda terms: terms & in_corpus
        return
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute(f"CREATE VIRTUAL TABLE page USING fts5(body, tokenize='{FTS_TOKENIZER}')")
        conn.executemany("INSERT INTO page(body) VALUES (?)", [(body,) for body in bodies])
        yield lambda terms: {
            term for term in terms if conn.execute("SELECT 1 FROM page WHERE page MATCH ?", (f'"{term}"',)).fetchone()
        }


def _subject_groups(queries: list[FixtureQuery]) -> list[list[FixtureQuery]]:
    """The questions of one subject, one per writing family, in family order."""
    size = len(_FAMILIES)
    return [queries[start : start + size] for start in range(0, len(queries), size)]


def test_a_corpus_stays_within_the_agreed_size(lang: Lang) -> None:
    assert len(build_pages(lang)) <= _MAX_PAGES
    assert len(build_queries(lang)) <= _MAX_QUERIES


def test_the_corpus_is_the_same_every_time_it_is_built(lang: Lang) -> None:
    assert build_pages(lang) == build_pages(lang)
    assert build_queries(lang) == build_queries(lang)


def test_every_group_holds_every_writing_family_and_both_splits(lang: Lang) -> None:
    queries = build_queries(lang)
    for kind in Kind:
        for split in Split:
            families = {query.family for query in queries if query.kind is kind and query.split is split}
            assert families == set(_FAMILIES), f"{lang}/{kind}/{split} lacks a writing family"


def test_a_relevant_question_names_a_page_of_the_corpus_and_no_other_question_does(lang: Lang) -> None:
    page_names = {page.name for page in build_pages(lang)}
    for query in build_queries(lang):
        if query.kind is Kind.RELEVANT:
            assert query.expected_page in page_names, query.text
        else:
            assert query.expected_page is None, query.text


def test_no_question_is_copied_from_a_page(lang: Lang) -> None:
    bodies = [page.body for page in build_pages(lang)]
    for query in build_queries(lang):
        assert not any(query.text in body for body in bodies), query.text


def test_the_four_writings_of_a_subject_differ(lang: Lang) -> None:
    for group in _subject_groups(build_queries(lang)):
        assert [query.family for query in group] == list(_FAMILIES)
        assert len({query.text for query in group}) == len(_FAMILIES), group[0].text


def test_what_a_writing_family_adds_to_a_question_is_in_no_page(lang: Lang, occurring: Occurring) -> None:
    """The filler of a verbose or long question and the misspelling of a typo carry no page content.

    So only the subject can retrieve a page, and a retrieval that needs every query word to match fails on the
    family by construction.
    """
    for group in _subject_groups(build_queries(lang)):
        raw_terms = _distinctive_terms(group[0].text, lang)
        for query in group[1:]:
            added = _distinctive_terms(query.text, lang) - raw_terms
            assert not occurring(added), f"{lang}/{query.family}: {sorted(occurring(added))} occur in a page"


def test_an_irrelevant_question_shares_nothing_with_the_corpus_and_a_neighbor_shares_its_domain(
    lang: Lang, occurring: Occurring
) -> None:
    for group in _subject_groups(build_queries(lang)):
        raw = group[0]
        shared = occurring(_distinctive_terms(raw.text, lang))
        if raw.kind is Kind.IRRELEVANT:
            assert not shared, f"{raw.text}: {sorted(shared)} occur in a page"
        elif raw.kind is Kind.NEIGHBOR:
            assert shared, f"{raw.text} shares no word with the domain it is a neighbor in"
