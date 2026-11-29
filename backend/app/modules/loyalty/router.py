import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, require_permission
from app.core.config import get_settings
from app.db.session import get_db
from app.models import Customer, LoyaltyEntry, User
from app.services import loyalty, segments
from app.services.audit import record_audit

router = APIRouter(tags=["loyalty"])
Money = Annotated[Decimal, Field(max_digits=12, decimal_places=2)]


class EntryOut(BaseModel):
    kind: str
    points: int
    balance_after: int
    note: str | None
    by: str | None
    created_at: datetime


class LoyaltyOut(BaseModel):
    customer_id: uuid.UUID
    balance: int
    balance_value: Money
    rupees_per_point: Money
    points_per_100: int
    entries: list[EntryOut]


class AdjustIn(BaseModel):
    points: int = Field(ge=-1_000_000, le=1_000_000)
    reason: str = Field(min_length=3, max_length=300)


class SegmentOut(BaseModel):
    id: str
    label: str
    description: str
    customers: int
    with_consent: int
    net_spend: Money


class MemberOut(BaseModel):
    customer_id: uuid.UUID
    name: str
    phone: str | None
    marketing_consent: bool
    orders: int
    net_spend: Money
    last_purchase: datetime | None


def _customer(db: Session, ctx: AuthContext, customer_id: uuid.UUID) -> Customer:
    c = db.get(Customer, customer_id)
    if c is None or c.business_id != ctx.business_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Customer not found")
    return c


def _out(db: Session, customer: Customer, limit: int = 50) -> LoyaltyOut:
    s = get_settings()
    rows = db.execute(
        select(LoyaltyEntry, User.full_name)
        .outerjoin(User, User.id == LoyaltyEntry.user_id)
        .where(LoyaltyEntry.customer_id == customer.id)
        .order_by(LoyaltyEntry.created_at.desc(), LoyaltyEntry.balance_after)
        .limit(limit)
    ).all()
    have = loyalty.balance(db, customer.id)
    return LoyaltyOut(
        customer_id=customer.id,
        balance=have,
        balance_value=loyalty.points_value(have),
        rupees_per_point=s.loyalty_rupees_per_point,
        points_per_100=s.loyalty_points_per_100,
        entries=[
            EntryOut(
                kind=e.kind, points=e.points, balance_after=e.balance_after, note=e.note,
                by=name, created_at=e.created_at,
            )
            for e, name in rows
        ],
    )  # fmt: skip


@router.get("/customers/{customer_id}/loyalty", response_model=LoyaltyOut)
def get_loyalty(
    customer_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("customer:read")),
    db: Session = Depends(get_db),
) -> LoyaltyOut:
    return _out(db, _customer(db, ctx, customer_id))


@router.post("/customers/{customer_id}/loyalty/adjust", response_model=LoyaltyOut)
def adjust(
    customer_id: uuid.UUID,
    body: AdjustIn,
    ctx: AuthContext = Depends(require_permission("loyalty:manage")),
    db: Session = Depends(get_db),
) -> LoyaltyOut:
    """A manager's correction (a goodwill gesture, a mistake), always with a reason."""
    if body.points == 0:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Enter a number of points")
    customer = loyalty.lock_customer(db, ctx.business_id, _customer(db, ctx, customer_id).id)
    if loyalty.balance(db, customer.id) + body.points < 0:
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "That would take the customer's points below zero"
        )
    loyalty.add_entry(
        db, business_id=ctx.business_id, customer_id=customer.id, kind="adjust",
        points=body.points, user_id=ctx.user.id, note=body.reason.strip(),
    )  # fmt: skip
    record_audit(
        db, business_id=ctx.business_id, user_id=ctx.user.id, action="loyalty.adjusted",
        entity_type="customer", entity_id=customer.id,
        after={"points": body.points, "reason": body.reason.strip()},
    )  # fmt: skip
    db.commit()
    return _out(db, customer)


def _need_sales(ctx: AuthContext) -> None:
    if "sale:read" not in ctx.permissions:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission to view sales")


@router.get("/segments", response_model=list[SegmentOut])
def list_segments(
    ctx: AuthContext = Depends(require_permission("customer:read")),
    db: Session = Depends(get_db),
) -> list[SegmentOut]:
    _need_sales(ctx)
    everyone = segments.members(db, ctx.business_id, set(ctx.store_ids))
    text = segments.describe()
    out = []
    for sid, _, _ in segments.SEGMENTS:
        mine = [m for m in everyone if m.segment == sid]
        out.append(
            SegmentOut(
                id=sid, label=text[sid][0], description=text[sid][1], customers=len(mine),
                with_consent=sum(1 for m in mine if m.customer.marketing_consent),
                net_spend=sum((m.net_spend for m in mine), Decimal("0.00")),
            )
        )  # fmt: skip
    return out


@router.get("/segments/{segment_id}/members", response_model=list[MemberOut])
def segment_members(
    segment_id: str,
    limit: int = Query(200, ge=1, le=1000),
    ctx: AuthContext = Depends(require_permission("customer:read")),
    db: Session = Depends(get_db),
) -> list[MemberOut]:
    _need_sales(ctx)
    if segment_id not in {s[0] for s in segments.SEGMENTS}:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown segment")
    mine = [
        m
        for m in segments.members(db, ctx.business_id, set(ctx.store_ids))
        if m.segment == segment_id
    ]
    mine.sort(key=lambda m: -m.net_spend)
    return [
        MemberOut(
            customer_id=m.customer.id, name=m.customer.name, phone=m.customer.phone,
            marketing_consent=m.customer.marketing_consent, orders=m.orders,
            net_spend=m.net_spend, last_purchase=m.last_purchase,
        )
        for m in mine[:limit]
    ]  # fmt: skip
