"""Startup purge of the retired integration-memory sync's data.

[INPUT]
app.server.warmup::_purge_retired_integration_memory (POS: background startup task)

[OUTPUT]
A failing purge only logs a warning.

[POS]
Contract of the startup purge step: it is non-critical (never an ERROR-level failed warmup task). That the warmup
run starts it is asserted with the rest of the run in ``test_run_async_warmup.py``.
"""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, patch

import pytest

from app.server import warmup
from app.server.warmup import _purge_retired_integration_memory

PURGE_TARGET = "app.services.memory.imports.retired_integration_memory_purge.purge_retired_integration_memory"


@pytest.mark.asyncio
async def test_a_successful_purge_runs_once() -> None:
    purge = AsyncMock(return_value=["vector collection integration_memory"])

    with patch(PURGE_TARGET, new=purge):
        await _purge_retired_integration_memory()

    purge.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_a_failing_purge_is_a_warning_not_a_failed_warmup(caplog: pytest.LogCaptureFixture) -> None:
    with (
        patch(PURGE_TARGET, new=AsyncMock(side_effect=RuntimeError("vector store is locked"))),
        caplog.at_level(logging.WARNING, logger=warmup.logger.name),
    ):
        await _purge_retired_integration_memory()

    records = [record for record in caplog.records if "Retired integration memory purge failed" in record.getMessage()]
    assert [record.levelno for record in records] == [logging.WARNING]
    assert "vector store is locked" in records[0].getMessage()
