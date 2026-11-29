import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, require_permission
from app.db.session import get_db
from app.models import Expense, User
from app.models.expenses import EXPENSE_CATEGORIES
from app.services.audit import record_audit
from app.services.reports import IST

router = APIRouter(prefix="/expenses", tags=["expenses"])
Amount = Annotated[Decimal, Field(max_digits=12, decimal_places=2)]


class ExpenseIn(BaseModel):
    store_id: uuid.UUID
    expense_date: date
    category: str = Field(pattern="^(" + "|".join(EXPENSE_CATEGORIES) + ")$")
    amount: Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]
    description: str | None = Field(default=None, max_length=300)


class VoidIn(BaseModel):
    reason: str = Field(min_length=3, max_length=300)


class ExpenseOut(BaseModel):
    id: uuid.UUID
    store_id: uuid.UUID
    expense_date: date
    category: str
    category_label: str
    amount: Amount
    description: str | None
    created_by_name: str | None
    created_at: datetime
    is_voided: bool
    void_reason: str | None
    voided_by_name: str | None


def _name(db: Session, user_id: uuid.UUID | None) -> str | None:
    user = db.get(User, user_id) if user_id else None
    return user.full_name if user else None


def _out(db: Session, e: Expense) -> ExpenseOut:
    return ExpenseOut(
        id=e.id,
        store_id=e.store_id,
        expense_date=e.expense_date,
        category=e.category,
        category_label=EXPENSE_CATEGORIES[e.category],
        amount=e.amount,
        description=e.description,
        created_by_name=_name(db, e.created_by),
        created_at=e.created_at,
        is_voided=e.voided_at is not None,
        void_reason=e.void_reason,
        voided_by_name=_name(db, e.voided_by),
    )


@router.get("/categories")
def categories(
    ctx: AuthContext = Depends(require_permission("expense:read")),
) -> list[dict[str, str]]:
    return [{"id": k, "label": v} for k, v in EXPENSE_CATEGORIES.items()]


@router.get("", response_model=list[ExpenseOut])
def list_expenses(
    store_id: uuid.UUID | None = None,
    start: date | None = Query(default=None, alias="from"),
    end: date | None = Query(default=None, alias="to"),
    category: str | None = None,
    include_voided: bool = False,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(require_permission("expense:read")),
    db: Session = Depends(get_db),
) -> list[ExpenseOut]:
    if store_id:
        ctx.require_store(store_id)
    stmt = select(Expense).where(
        Expense.business_id == ctx.business_id,
        Expense.store_id.in_({store_id} if store_id else ctx.store_ids),
    )
    if start:
        stmt = stmt.where(Expense.expense_date >= start)
    if end:
        stmt = stmt.where(Expense.expense_date <= end)
    if category:
        stmt = stmt.where(Expense.category == category)
    if not include_voided:
        stmt = stmt.where(Expense.voided_at.is_(None))
    rows = db.scalars(
        stmt.order_by(Expense.expense_date.desc(), Expense.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return [_out(db, e) for e in rows]


@router.post("", response_model=ExpenseOut, status_code=status.HTTP_201_CREATED)
def create_expense(
    body: ExpenseIn,
    ctx: AuthContext = Depends(require_permission("expense:write")),
    db: Session = Depends(get_db),
) -> ExpenseOut:
    ctx.require_store(body.store_id)
    if body.expense_date > datetime.now(IST).date():
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "An expense cannot be dated in the future"
        )
    e = Expense(
        business_id=ctx.business_id,
        store_id=body.store_id,
        expense_date=body.expense_date,
        category=body.category,
        amount=body.amount,
        description=body.description.strip() if body.description else None,
        created_by=ctx.user.id,
    )
    db.add(e)
    db.flush()
    record_audit(
        db,
        business_id=ctx.business_id,
        user_id=ctx.user.id,
        action="expense.created",
        entity_type="expense",
        entity_id=e.id,
        after={
            "category": e.category,
            "amount": str(e.amount),
            "date": e.expense_date.isoformat(),
        },
    )
    db.commit()
    return _out(db, e)


@router.post("/{expense_id}/void", response_model=ExpenseOut)
def void_expense(
    expense_id: uuid.UUID,
    body: VoidIn,
    ctx: AuthContext = Depends(require_permission("expense:write")),
    db: Session = Depends(get_db),
) -> ExpenseOut:
    e = db.execute(
        select(Expense)
        .where(Expense.id == expense_id, Expense.business_id == ctx.business_id)
        .with_for_update()
    ).scalar_one_or_none()
    if e is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Expense not found")
    ctx.require_store(e.store_id)
    if e.voided_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This expense has already been voided")
    e.voided_at = datetime.now(IST)
    e.voided_by = ctx.user.id
    e.void_reason = body.reason.strip()
    record_audit(
        db,
        business_id=ctx.business_id,
        user_id=ctx.user.id,
        action="expense.voided",
        entity_type="expense",
        entity_id=e.id,
        before={"amount": str(e.amount), "category": e.category},
        after={"reason": e.void_reason},
    )
    db.commit()
    return _out(db, e)
