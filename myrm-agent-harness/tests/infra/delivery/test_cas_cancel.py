"""Tests for atomic CAS delivery cancellation in ``infra.delivery.cas_cancel``."""

from __future__ import annotations

import pytest
from myrm_agent_harness.infra.delivery import (
    QueuedDelivery,
    cancel_delivery_if_pending,
    load_pending_deliveries,
    save_delivery,
)


@pytest.mark.asyncio
async def test_cancel_delivery_wins_when_pending_and_loses_when_attempting(tmp_path) -> None:
    pending = QueuedDelivery(
        id="deliv-p",
        channel="slack",
        recipient="#ops",
        content={"content": "hello"},
        enqueued_at=1.0,
        phase="pending",
    )
    attempting = QueuedDelivery(
        id="deliv-a",
        channel="slack",
        recipient="#ops",
        content={"content": "sending"},
        enqueued_at=2.0,
        phase="attempting",
    )
    await save_delivery(pending, base_dir=tmp_path)
    await save_delivery(attempting, base_dir=tmp_path)

    assert await cancel_delivery_if_pending("deliv-p", base_dir=tmp_path) is True
    assert await cancel_delivery_if_pending("deliv-p", base_dir=tmp_path) is False
    assert await cancel_delivery_if_pending("deliv-a", base_dir=tmp_path) is False

    remaining = await load_pending_deliveries(base_dir=tmp_path)
    assert [item.id for item in remaining] == ["deliv-a"]
