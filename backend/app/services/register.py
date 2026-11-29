"""The cash drawer. Expected cash is worked out from the records, never typed in:

    opening float + cash taken for sales + cash paid in - cash paid out - cash refunded

"Cash taken for sales" is every confirmed cash payment recorded in the store while the drawer was
open, so an offline sale counts in the shift during which it reaches the server. Card and UPI
money never enters the drawer, and a credit note used in an exchange is not cash either."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Payment, Refund, RegisterEntry, RegisterSession, Sale, SaleReturn

ZERO = Decimal("0.00")


@dataclass
class Figures:
    opening_float: Decimal
    cash_sales: Decimal
    pay_ins: Decimal
    pay_outs: Decimal
    cash_refunds: Decimal

    @property
    def expected(self) -> Decimal:
        return (
            self.opening_float + self.cash_sales + self.pay_ins - self.pay_outs - self.cash_refunds
        )


def figures(db: Session, session: RegisterSession) -> Figures:
    until = session.closed_at or datetime.now(UTC)
    cash_sales = db.scalar(
        select(func.coalesce(func.sum(Payment.amount), ZERO))
        .join(Sale, Sale.id == Payment.sale_id)
        .where(
            Sale.store_id == session.store_id,
            Payment.method == "cash",
            Payment.status == "confirmed",
            Payment.created_at >= session.opened_at,
            Payment.created_at <= until,
        )
    )
    cash_refunds = db.scalar(
        select(func.coalesce(func.sum(Refund.amount), ZERO))
        .join(SaleReturn, SaleReturn.id == Refund.return_id)
        .where(
            SaleReturn.store_id == session.store_id,
            Refund.method == "cash",
            Refund.created_at >= session.opened_at,
            Refund.created_at <= until,
        )
    )
    entries = dict(
        db.execute(
            select(RegisterEntry.kind, func.sum(RegisterEntry.amount))
            .where(RegisterEntry.session_id == session.id)
            .group_by(RegisterEntry.kind)
        ).all()
    )
    return Figures(
        opening_float=session.opening_float,
        cash_sales=cash_sales or ZERO,
        pay_ins=entries.get("pay_in", ZERO),
        pay_outs=entries.get("pay_out", ZERO),
        cash_refunds=cash_refunds or ZERO,
    )


def open_session(db: Session, store_id: uuid.UUID) -> RegisterSession | None:
    return db.scalars(
        select(RegisterSession).where(
            RegisterSession.store_id == store_id, RegisterSession.closed_at.is_(None)
        )
    ).first()
