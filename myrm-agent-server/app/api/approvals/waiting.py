"""Unified Waiting view and CAS cancel HTTP endpoints for approvals and outbound queue.

[INPUT]
- services.approvals.waiting_view::collect_waiting_entries, cancel_waiting_item, WaitingKind (POS: R14 waiting domain)

[OUTPUT]
- router: ``GET /waiting`` and ``POST /waiting/{kind}/{source_id}/cancel`` (mounted under ``/approvals``)

[POS]
Sub-router mounted ahead of wildcard ``/{approval_id}/...`` routes in ``api/approvals/router.py``.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

router = APIRouter()


@router.get("/waiting")
async def list_waiting_outbound() -> dict[str, object]:
    """Read-only unified view over pending outbound drafts, queued deliveries, and timers."""
    from app.services.approvals.waiting_view import collect_waiting_entries

    entries = await collect_waiting_entries()
    return {
        "entries": [
            {
                "kind": entry.kind.value,
                "source_id": entry.source_id,
                "status": entry.status,
                "target": entry.target,
                "summary": entry.summary,
                "created_at": entry.created_at,
            }
            for entry in entries
        ]
    }


@router.post("/waiting/{kind}/{source_id}/cancel")
async def cancel_waiting_outbound(kind: str, source_id: str) -> dict[str, str]:
    """Atomically cancel a waiting draft or queued delivery via CAS arbitration."""
    from app.services.approvals.waiting_view import WaitingKind, cancel_waiting_item

    try:
        parsed_kind = WaitingKind(kind)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported waiting kind: {kind}",
        ) from exc

    if parsed_kind == WaitingKind.TIMER:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Timers are read-only in Waiting view; cancel via cron endpoints",
        )

    outcome = await cancel_waiting_item(parsed_kind, source_id)
    return {
        "kind": parsed_kind.value,
        "source_id": source_id,
        "outcome": outcome.value,
    }
