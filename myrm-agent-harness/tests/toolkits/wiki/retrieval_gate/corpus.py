"""Deterministic synthetic wiki corpora and question families for the retrieval quality gates.

A page is about one subject, a modifier and a head noun ("edge router"), and states one property of it
("timeout") with a value. Head nouns are unique in a corpus while modifiers and property names repeat inside a
domain, so only the head noun singles a page out, as it has to for a real question. Every page ends with a
"see also" sentence naming the head nouns of the other pages of its domain, as linked pages do: a head noun
is the subject of its own page and a passing mention on its siblings, so a ranking has to weigh how often and
how rarely a term occurs, not only whether it occurs.

Every subject is asked four ways, the ways people write to a search box: bare keywords (raw), with one
transposed letter (typo), wrapped in a long chatty request (verbose) and inside a long sentence about the
asker's situation (long). A question is written from its subject and never copied from a page. Each subject is
asked about three things: a page the corpus has (relevant), a head noun the corpus has no page for inside a
domain it covers (neighbor), and a topic the corpus knows nothing about (irrelevant).
"""

from __future__ import annotations

from dataclasses import dataclass

from .corpus_types import Domain, Family, FixturePage, FixtureQuery, Kind, Lang, Split
from .pack_en import EN
from .pack_zh import ZH

_PACKS = {Lang.EN: EN, Lang.ZH: ZH}

# Every second page is a question target; the others are distractors that share its modifiers and properties.
_TARGET_STRIDE = 2
# One question subject in four goes to the holdout split.
_HOLDOUT_STRIDE = 4


@dataclass(frozen=True, slots=True)
class _Subject:
    text: str
    head: str
    domain: Domain
    prop: str
    value: str
    condition: str


def _subjects(lang: Lang) -> list[_Subject]:
    """Every page's subject; the property cycles with the head so every property of a domain is used."""
    pack = _PACKS[lang]
    subjects: list[_Subject] = []
    for domain_index, domain in enumerate(pack.domains):
        for head_index, head in enumerate(domain.heads):
            modifier = pack.modifiers[(domain_index * 3 + head_index) % len(pack.modifiers)]
            prop, value = domain.properties[(head_index // 2 + head_index % 2 * 2) % len(domain.properties)]
            condition = domain.conditions[head_index % len(domain.conditions)]
            subjects.append(_Subject(pack.join.join((modifier, head)), head, domain, prop, value, condition))
    return subjects


def _page_name(lang: Lang, subject: str) -> str:
    return subject.title() if lang is Lang.EN else subject


def build_pages(lang: Lang) -> list[FixturePage]:
    pack = _PACKS[lang]
    return [
        FixturePage(
            name=_page_name(lang, subject.text),
            body=pack.page_template.format(
                Subject=subject.text[0].upper() + subject.text[1:],
                subject=subject.text,
                descriptor=subject.domain.descriptor,
                action1=subject.domain.actions[0],
                action2=subject.domain.actions[1],
                prop=subject.prop,
                value=subject.value,
                condition=subject.condition,
                related=pack.list_join.join(head for head in subject.domain.heads if head != subject.head),
            ),
        )
        for subject in _subjects(lang)
    ]


def _transpose(lang: Lang, subject: str) -> str:
    """Swap the third and fourth letters of the subject's head noun, the typo a keyboard makes most."""
    if lang is Lang.ZH:
        return subject[:2] + subject[3] + subject[2] + subject[4:]
    *lead, last = subject.split(" ")
    return " ".join([*lead, last[:2] + last[3] + last[2] + last[4:]])


def _write(lang: Lang, family: Family, subject: str, prop: str, ordinal: int) -> str:
    pack = _PACKS[lang]
    if family is Family.RAW:
        return pack.raw_template.format(subject=subject, prop=prop)
    if family is Family.TYPO:
        return pack.raw_template.format(subject=_transpose(lang, subject), prop=prop)
    if family is Family.VERBOSE:
        raw = pack.raw_template.format(subject=subject, prop=prop)
        return pack.verbose_frames[ordinal % len(pack.verbose_frames)].format(raw=raw)
    return pack.long_frames[ordinal % len(pack.long_frames)].format(subject=subject, prop=prop)


def _split(ordinal: int) -> Split:
    return Split.HOLDOUT if ordinal % _HOLDOUT_STRIDE == _HOLDOUT_STRIDE - 1 else Split.DEV


def build_queries(lang: Lang) -> list[FixtureQuery]:
    pack = _PACKS[lang]
    queries: list[FixtureQuery] = []

    def add(kind: Kind, ordinal: int, subject: str, prop: str, expected: str | None) -> None:
        queries.extend(
            FixtureQuery(_write(lang, family, subject, prop, ordinal), lang, kind, family, _split(ordinal), expected)
            for family in Family
        )

    for ordinal, subject in enumerate(_subjects(lang)[::_TARGET_STRIDE]):
        add(Kind.RELEVANT, ordinal, subject.text, subject.prop, _page_name(lang, subject.text))
    for ordinal, domain in enumerate(pack.domains):
        modifier = pack.modifiers[ordinal % len(pack.modifiers)]
        add(Kind.NEIGHBOR, ordinal, pack.join.join((modifier, domain.unseen_head)), domain.properties[0][0], None)
    for ordinal, (topic, prop) in enumerate(pack.irrelevant):
        add(Kind.IRRELEVANT, ordinal, topic, prop, None)
    return queries
