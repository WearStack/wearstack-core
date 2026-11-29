import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, require_permission
from app.db.session import get_db
from app.models import RegisterEntry, RegisterSession, User
from app.services.audit import record_audit
from app.services.register import Figures, figures, open_session

router = APIRouter(prefix="/register", tags=["register"])
Amount = Annotated[Decimal, Field(max_digits=12, decimal_places=2)]
NonNegative = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
Positive = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]


class OpenIn(BaseModel):
    store_id: uuid.UUID
    opening_float: NonNegative


class EntryIn(BaseModel):
    store_id: uuid.UUID
    kind: Literal["pay_in", "pay_out"]
    amount: Positive
    reason: str = Field(min_length=3, max_length=300)


class CloseIn(BaseModel):
    store_id: uuid.UUID
    counted_cash: NonNegative
    note: str | None = Field(default=None, max_length=500)


class FiguresOut(BaseModel):
    opening_float: Amount
    cash_sales: Amount
    pay_ins: Amount
    pay_outs: Amount
    cash_refunds: Amount
    expected_cash: Amount


class EntryOut(BaseModel):
    id: uuid.UUID
    kind: str
    amount: Amount
    reason: str
    user_name: str | None
    created_at: datetime


class SessionOut(BaseModel):
    id: uuid.UUID
    store_id: uuid.UUID
    is_open: bool
    opened_at: datetime
    opened_by_name: str | None
    closed_at: datetime | None
    closed_by_name: str | None
    counted_cash: Amount | None
    variance: Amount | None  # counted minus expected: negative means cash is missing
    close_note: str | None
    figures: FiguresOut
    entries: list[EntryOut]


def _name(db: Session, user_id: uuid.UUID | None) -> str | None:
    user = db.get(User, user_id) if user_id else None
    return user.full_name if user else None


def _figures_out(f: Figures, expected: Decimal | None = None) -> FiguresOut:
    return FiguresOut(
        opening_float=f.opening_float,
        cash_sales=f.cash_sales,
        pay_ins=f.pay_ins,
        pay_outs=f.pay_outs,
        cash_refunds=f.cash_refunds,
        expected_cash=expected if expected is not None else f.expected,
    )


def _detail(db: Session, s: RegisterSession) -> SessionOut:
    entries = db.scalars(
        select(RegisterEntry)
        .where(RegisterEntry.session_id == s.id)
        .order_by(RegisterEntry.created_at)
    )
    return SessionOut(
        id=s.id,
        store_id=s.store_id,
        is_open=s.closed_at is None,
        opened_at=s.opened_at,
        opened_by_name=_name(db, s.opened_by),
        closed_at=s.closed_at,
        closed_by_name=_name(db, s.closed_by),
        counted_cash=s.counted_cash,
        variance=s.variance,
        close_note=s.close_note,
        # A closed shift shows the expected cash that was fixed when it closed.
        figures=_figures_out(figures(db, s), s.expected_cash),
        entries=[
            EntryOut(
                id=e.id,
                kind=e.kind,
                amount=e.amount,
                reason=e.reason,
                user_name=_name(db, e.user_id),
                created_at=e.created_at,
            )
            for e in entries
        ],
    )


def _lock_open(db: Session, store_id: uuid.UUID) -> RegisterSession:
    session = db.scalars(
        select(RegisterSession)
        .where(RegisterSession.store_id == store_id, RegisterSession.closed_at.is_(None))
        .with_for_update()
    ).first()
    if session is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "The register is not open: open it first")
    return session


@router.get("/current", response_model=SessionOut | None)
def current(
    store_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("register:manage")),
    db: Session = Depends(get_db),
) -> SessionOut | None:
    ctx.require_store(store_id)
    session = open_session(db, store_id)
    return _detail(db, session) if session else None


@router.post("/open", response_model=SessionOut, status_code=status.HTTP_201_CREATED)
def open_register(
    body: OpenIn,
    ctx: AuthContext = Depends(require_permission("register:manage")),
    db: Session = Depends(get_db),
) -> SessionOut:
    ctx.require_store(body.store_id)
    if open_session(db, body.store_id):
        raise HTTPException(status.HTTP_409_CONFLICT, "The register is already open")
    session = RegisterSession(
        business_id=ctx.business_id,
        store_id=body.store_id,
        opened_by=ctx.user.id,
        opened_at=datetime.now(UTC),
        opening_float=body.opening_float,
    )
    db.add(session)
    try:
        db.flush()
    except IntegrityError:  # another till opened it at the same moment
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "The register is already open") from None
    record_audit(
        db,
        business_id=ctx.business_id,
        user_id=ctx.user.id,
        action="register.opened",
        entity_type="register_session",
        entity_id=session.id,
        after={"opening_float": str(body.opening_float)},
    )
    db.commit()
    return _detail(db, session)


@router.post("/entries", response_model=SessionOut, status_code=status.HTTP_201_CREATED)
def add_entry(
    body: EntryIn,
    ctx: AuthContext = Depends(require_permission("register:manage")),
    db: Session = Depends(get_db),
) -> SessionOut:
    ctx.require_store(body.store_id)
    session = _lock_open(db, body.store_id)
    if body.kind == "pay_out" and body.amount > figures(db, session).expected:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "There is not that much cash in the drawer to pay out"
        )
    db.add(
        RegisterEntry(
            business_id=ctx.business_id,
            session_id=session.id,
            kind=body.kind,
            amount=body.amount,
            reason=body.reason.strip(),
            user_id=ctx.user.id,
        )
    )
    record_audit(
        db,
        business_id=ctx.business_id,
        user_id=ctx.user.id,
        action=f"register.{body.kind}",
        entity_type="register_session",
        entity_id=session.id,
        after={"amount": str(body.amount), "reason": body.reason.strip()},
    )
    db.commit()
    return _detail(db, session)


@router.post("/close", response_model=SessionOut)
def close_register(
    body: CloseIn,
    ctx: AuthContext = Depends(require_permission("register:manage")),
    db: Session = Depends(get_db),
) -> SessionOut:
    ctx.require_store(body.store_id)
    session = _lock_open(db, body.store_id)
    expected = figures(db, session).expected
    variance = body.counted_cash - expected
    note = body.note.strip() if body.note and body.note.strip() else None
    if variance != 0 and note is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"The count is {abs(variance)} {'over' if variance > 0 else 'short'}: "
            "write a note saying why before closing",
        )
    session.closed_by = ctx.user.id
    session.closed_at = datetime.now(UTC)
    session.expected_cash = expected
    session.counted_cash = body.counted_cash
    session.variance = variance
    session.close_note = note
    record_audit(
        db,
        business_id=ctx.business_id,
        user_id=ctx.user.id,
        action="register.closed",
        entity_type="register_session",
        entity_id=session.id,
        after={
            "expected": str(expected),
            "counted": str(body.counted_cash),
            "variance": str(variance),
        },
    )
    db.commit()
    return _detail(db, session)


@router.get("/sessions", response_model=list[SessionOut])
def sessions(
    store_id: uuid.UUID,
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(require_permission("register:manage")),
    db: Session = Depends(get_db),
) -> list[SessionOut]:
    ctx.require_store(store_id)
    rows = db.scalars(
        select(RegisterSession)
        .where(RegisterSession.store_id == store_id, RegisterSession.business_id == ctx.business_id)
        .order_by(RegisterSession.opened_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return [_detail(db, s) for s in rows]
