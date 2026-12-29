"""Fixtures shared by the catalog tests."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from myrm_agent_harness.toolkits.llms.catalog import store


@pytest.fixture(autouse=True)
def _isolated_catalog_snapshot() -> Iterator[None]:
    """Snapshot swaps a test makes never outlive it."""
    store.reset_catalog_snapshot()
    yield
    store.reset_catalog_snapshot()
