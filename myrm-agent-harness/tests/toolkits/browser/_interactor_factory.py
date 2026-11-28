"""Builds an Interactor over a page double with refs already in its table, for the unit tests."""

from __future__ import annotations

from collections.abc import Mapping

from patchright.async_api import Page

from myrm_agent_harness.toolkits.browser.pool.humanize_config import HumanizeConfig
from myrm_agent_harness.toolkits.browser.session.interactor import Interactor
from myrm_agent_harness.toolkits.browser.snapshot import RefInfo


def make_interactor(
    page: Page,
    refs: Mapping[str, RefInfo] | None = None,
    *,
    last_snapshot_url: str | None = None,
    humanize: HumanizeConfig | None = None,
) -> Interactor:
    """An interactor whose table holds ``refs`` as one snapshot of the current document left them."""
    interactor = Interactor(page, last_snapshot_url, humanize)
    if refs:
        interactor.refs.merge(refs, blocked={}, document="test-document", reach=None, url=last_snapshot_url or "")
        interactor.refs.last_snapshot_url = last_snapshot_url
    return interactor
