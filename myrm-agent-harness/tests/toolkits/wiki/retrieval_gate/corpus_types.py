"""Vocabulary of the retrieval gate fixtures: what a page, a question and a language pack are made of."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Lang(StrEnum):
    EN = "en"
    ZH = "zh"


class Kind(StrEnum):
    RELEVANT = "relevant"
    NEIGHBOR = "neighbor"
    IRRELEVANT = "irrelevant"


class Family(StrEnum):
    RAW = "raw"
    TYPO = "typo"
    VERBOSE = "verbose"
    LONG = "long"


class Split(StrEnum):
    """Thresholds are tuned on the dev split only; the holdout split confirms them."""

    DEV = "dev"
    HOLDOUT = "holdout"


@dataclass(frozen=True, slots=True)
class FixturePage:
    name: str
    body: str


@dataclass(frozen=True, slots=True)
class FixtureQuery:
    text: str
    lang: Lang
    kind: Kind
    family: Family
    split: Split
    expected_page: str | None


@dataclass(frozen=True, slots=True)
class Domain:
    descriptor: str
    heads: tuple[str, ...]
    unseen_head: str
    properties: tuple[tuple[str, str], ...]
    actions: tuple[str, str]
    conditions: tuple[str, str]


@dataclass(frozen=True, slots=True)
class LanguagePack:
    modifiers: tuple[str, ...]
    domains: tuple[Domain, ...]
    irrelevant: tuple[tuple[str, str], ...]
    join: str
    list_join: str
    page_template: str
    raw_template: str
    verbose_frames: tuple[str, ...]
    long_frames: tuple[str, ...]
