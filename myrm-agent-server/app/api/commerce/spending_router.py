"""Spending Limit Gate API Endpoints.

[INPUT]
- fastapi::APIRouter, Query, HTTPException, status
- pydantic::BaseModel, Field
- app.commerce.budget_service::CommerceBudgetConfigDTO, get_commerce_budget_service
- app.schemas.responses::StandardSuccessResponse, create_success_response

[OUTPUT]
- GET /api/v1/commerce/spending/budget: Real-time budget metrics and active reservations
- PUT /api/v1/commerce/spending/budget: Update spending caps and allowed merchants
- POST /api/v1/commerce/spending/freeze: Emergency circuit breaker freeze/unfreeze
- POST /api/v1/commerce/spending/preauth: Request atomic pre-authorization voucher
- POST /api/v1/commerce/spending/commit: Finalize a completed transaction and record its entry hash and action digest
- POST /api/v1/commerce/spending/release: Release an unused reservation (ledger status becomes refunded; no funds move)
- GET /api/v1/commerce/spending/ledger: Fetch audit ledger entries

[POS]
Server-level commerce security API in app/api/commerce/.
Exposes the spending limit gate over REST: caps, merchant allowlist, freeze, reservations and ledger.
"""

from __future__ import annotations

import logging
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.commerce.budget_service import (
    CommerceBudgetConfigDTO,
    get_commerce_budget_service,
)
from app.database.connection import get_db
from app.schemas.responses import StandardSuccessResponse, create_success_response
from app.services.commerce.execution_receipts import build_receipt

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/commerce/spending", tags=["commerce-spending"])


class FreezeRequest(BaseModel):
    """Request payload to toggle emergency spending freeze."""

    freeze: bool = Field(description="True to freeze, False to unfreeze")


class PreAuthRequest(BaseModel):
    """Request payload for an agent attempting micro-payment pre-authorization."""

    merchant_domain: str = Field(description="Target merchant domain e.g. namesilo.com")
    amount_cents: int = Field(gt=0, description="Amount in integer USD Cents")
    session_id: str = Field(default="global", description="Agent session ID")
    task_id: str | None = Field(default=None, description="Optional task ID")
    idempotency_key: str = Field(default="", description="Optional idempotency key")


class CommitRequest(BaseModel):
    """Request payload to finalize an executed payment."""

    lease_id: str = Field(description="Reserved lease ID")
    idempotency_key: str = Field(default="", description="Idempotency key")


class ReleaseRequest(BaseModel):
    """Request payload to release an unspent reservation."""

    lease_id: str = Field(description="Reserved lease ID")


@router.get("/budget", response_model=StandardSuccessResponse)
async def get_budget_status() -> StandardSuccessResponse:
    """Retrieve spending gate status and current limits."""
    service = get_commerce_budget_service()
    status_dto = service.get_status()
    return create_success_response(status_dto)


@router.put("/budget", response_model=StandardSuccessResponse)
async def update_budget_config(
    payload: CommerceBudgetConfigDTO,
) -> StandardSuccessResponse:
    """Update spending limits and merchant domain whitelist."""
    service = get_commerce_budget_service()
    updated_status = service.update_config(payload)
    return create_success_response(updated_status)


@router.post("/freeze", response_model=StandardSuccessResponse)
async def set_emergency_freeze(
    payload: FreezeRequest,
) -> StandardSuccessResponse:
    """Emergency circuit breaker: freeze or unfreeze the spending gate."""
    service = get_commerce_budget_service()
    status_dto = service.set_freeze(payload.freeze)
    return create_success_response(status_dto)


@router.post("/preauth", response_model=StandardSuccessResponse)
async def pre_authorize_spend(
    payload: PreAuthRequest,
) -> StandardSuccessResponse:
    """Request an atomic spend lease and signed voucher before executing payment."""
    service = get_commerce_budget_service()
    res = service.pre_authorize_spend(
        merchant_domain=payload.merchant_domain,
        amount_cents=payload.amount_cents,
        session_id=payload.session_id,
        task_id=payload.task_id,
        idempotency_key=payload.idempotency_key,
    )
    if not res.success:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": res.code, "message": res.message},
        )
    return create_success_response(res)


@router.post("/commit", response_model=StandardSuccessResponse)
async def commit_spend(
    payload: CommitRequest,
) -> StandardSuccessResponse:
    """Commit an executed spend lease and record its entry hash and action digest in the ledger."""
    service = get_commerce_budget_service()
    res = service.commit_spend(
        lease_id=payload.lease_id,
        idempotency_key=payload.idempotency_key,
    )
    if not res.get("success"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=res,
        )
    return create_success_response(res)


@router.post("/release", response_model=StandardSuccessResponse)
async def release_spend(
    payload: ReleaseRequest,
) -> StandardSuccessResponse:
    """Release a reserved spend lease if transaction aborted or failed."""
    service = get_commerce_budget_service()
    released = service.release_spend(payload.lease_id)
    return create_success_response({"released": released})


@router.get("/ledger", response_model=StandardSuccessResponse)
async def get_spending_ledger(
    session_id: str | None = Query(default=None, description="Filter by session ID"),
    limit: int = Query(default=50, ge=1, le=200, description="Max records to return"),
) -> StandardSuccessResponse:
    """Fetch spending gate audit ledger entries."""
    service = get_commerce_budget_service()
    entries = service.list_ledger_entries(session_id=session_id, limit=limit)
    return create_success_response(entries)


@router.get("/receipts", response_model=StandardSuccessResponse)
async def get_execution_receipts(
    session_id: str | None = Query(default=None, description="Filter by session ID"),
    limit: int = Query(default=50, ge=1, le=200, description="Max receipts to return"),
    db: AsyncSession = Depends(get_db),
) -> StandardSuccessResponse:
    """Return verifiable execution receipts and current circuit breaker evaluation."""
    from app.database.models.outbound_action_ledger import OutboundActionLedgerModel

    service = get_commerce_budget_service()
    spend_receipts = [asdict(item) for item in service.list_execution_receipts(session_id=session_id, limit=limit)]

    stmt = select(OutboundActionLedgerModel).order_by(OutboundActionLedgerModel.created_at.desc()).limit(limit)
    if session_id:
        stmt = stmt.where(OutboundActionLedgerModel.session_id == session_id)
    outbound_rows = (await db.execute(stmt)).scalars().all()
    outbound_receipts = [
        asdict(
            build_receipt(
                ledger_id=row.id,
                action_digest=row.content_hash or "",
                tool_name=row.channel,
                params={"target": row.target or "", "session_id": row.session_id or ""},
                timestamp=row.created_at.isoformat() if row.created_at else "",
                external_confirmation=row.outcome,
            )
        )
        for row in outbound_rows
    ]
    breaker_state = service.evaluate_circuit_breaker()
    return create_success_response(
        {
            "breaker_state": breaker_state,
            "receipts": spend_receipts + outbound_receipts,
        }
    )
