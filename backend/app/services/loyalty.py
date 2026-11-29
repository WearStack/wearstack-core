"""Loyalty points.

* Earning: points = floor(amount paid x points per Rs.100 / 100). "Amount paid" is the sale total
  minus whatever points paid for, so redeeming points does not earn more points.
* Redeeming: points pay part (or all) of a sale at a fixed rupee value per point. Online only.
* Returns take back the points the returned goods earned (in proportion to what is credited),
  never more than were earned and never below zero.
* Every change is an entry in an append-only ledger. The balance is the sum of the entries,
  computed while the customer's row is locked, so two tills cannot spend the same points.
"""

import math
import uuid
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Customer, LoyaltyEntry, Sale


def lock_customer(db: Session, business_id: uuid.UUID, customer_id: uuid.UUID) -> Customer:
    customer = db.execute(
        select(Customer)
        .where(Customer.id == customer_id, Customer.business_id == business_id)
        .with_for_update()
    ).scalar_one_or_none()
    if customer is None:
        raise LookupError("Customer not found")
    return customer


def balance(db: Session, customer_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.coalesce(func.sum(LoyaltyEntry.points), 0)).where(
                LoyaltyEntry.customer_id == customer_id
            )
        )
        or 0
    )


def points_value(points: int) -> Decimal:
    """What redeeming this many points is worth, in rupees."""
    return (get_settings().loyalty_rupees_per_point * points).quantize(Decimal("0.01"))


def points_for(amount: Decimal) -> int:
    """Points earned on an amount of money."""
    if amount <= 0:
        return 0
    return math.floor(amount * get_settings().loyalty_points_per_100 / 100)


def add_entry(
    db: Session,
    *,
    business_id: uuid.UUID,
    customer_id: uuid.UUID,
    kind: str,
    points: int,
    user_id: uuid.UUID | None,
    sale_id: uuid.UUID | None = None,
    return_id: uuid.UUID | None = None,
    note: str | None = None,
) -> LoyaltyEntry:
    """Appends to the ledger. The caller holds the customer lock."""
    entry = LoyaltyEntry(
        business_id=business_id,
        customer_id=customer_id,
        kind=kind,
        points=points,
        balance_after=balance(db, customer_id) + points,
        sale_id=sale_id,
        return_id=return_id,
        note=note,
        user_id=user_id,
    )
    db.add(entry)
    db.flush()
    return entry


def earn_for_sale(
    db: Session,
    *,
    business_id: uuid.UUID,
    customer_id: uuid.UUID,
    sale_id: uuid.UUID,
    amount_paid: Decimal,
    user_id: uuid.UUID | None,
) -> int:
    points = points_for(amount_paid)
    if points:
        lock_customer(db, business_id, customer_id)
        add_entry(
            db, business_id=business_id, customer_id=customer_id, kind="earn", points=points,
            user_id=user_id, sale_id=sale_id, note="Earned on sale",
        )  # fmt: skip
    return points


def reverse_for_return(
    db: Session,
    *,
    business_id: uuid.UUID,
    sale: Sale,
    return_id: uuid.UUID,
    credit_total: Decimal,
    user_id: uuid.UUID | None,
) -> int:
    """Takes back the points that the returned part of a sale earned. Returns how many."""
    if sale.customer_id is None or credit_total <= 0 or sale.grand_total <= 0:
        return 0
    earned = db.scalar(
        select(func.coalesce(func.sum(LoyaltyEntry.points), 0)).where(
            LoyaltyEntry.sale_id == sale.id, LoyaltyEntry.kind == "earn"
        )
    )
    if not earned:
        return 0
    already = -int(
        db.scalar(
            select(func.coalesce(func.sum(LoyaltyEntry.points), 0)).where(
                LoyaltyEntry.sale_id == sale.id, LoyaltyEntry.kind == "reverse"
            )
        )
        or 0
    )
    share = Decimal(credit_total) / sale.grand_total
    want = min(math.ceil(Decimal(int(earned)) * share), int(earned) - already)
    lock_customer(db, business_id, sale.customer_id)
    take = min(max(want, 0), balance(db, sale.customer_id))  # never below zero
    if take <= 0:
        return 0
    add_entry(
        db, business_id=business_id, customer_id=sale.customer_id, kind="reverse", points=-take,
        user_id=user_id, sale_id=sale.id, return_id=return_id, note="Goods returned",
    )  # fmt: skip
    return take
