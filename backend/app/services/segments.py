"""Customer segments, worked out from what customers actually bought. Each customer is in exactly
one segment, the first that applies:

  prospect    has never bought
  lapsed      last bought more than N days ago (default 90): worth winning back
  high_value  spent at least the threshold over the last 12 months (default Rs.10,000), net of
              returns
  repeat      bought at least twice (default)
  new         bought once, recently

The thresholds are settings. Segments are computed on demand from the sales and returns, so they
are always current and there is nothing to keep in sync."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Customer, Sale, SaleReturn

SEGMENTS: list[tuple[str, str, str]] = [
    ("high_value", "High value", "Spent a lot in the last 12 months"),
    ("repeat", "Repeat customers", "Have bought more than once and are still active"),
    ("new", "New customers", "Bought once, recently"),
    ("lapsed", "Lapsed", "Have not bought for a while: worth winning back"),
    ("prospect", "Never bought", "In your customer list but have not bought yet"),
]
ZERO = Decimal("0.00")


@dataclass
class Member:
    customer: Customer
    segment: str
    orders: int
    net_spend: Decimal  # lifetime, net of returns
    last_purchase: datetime | None


def describe() -> dict[str, tuple[str, str]]:
    s = get_settings()
    text = {
        "high_value": f"Spent Rs.{s.segment_high_value_rupees:,.0f} or more in the last 12 months",
        "repeat": f"Bought {s.segment_repeat_orders}+ times and bought in the last "
        f"{s.segment_lapsed_days} days",
        "new": f"Bought once, within the last {s.segment_lapsed_days} days",
        "lapsed": f"Last bought more than {s.segment_lapsed_days} days ago: worth winning back",
        "prospect": "In your customer list but have not bought yet",
    }
    return {sid: (label, text[sid]) for sid, label, _ in SEGMENTS}


def classify(orders: int, last: datetime | None, spend_12m: Decimal, now: datetime) -> str:
    s = get_settings()
    if orders == 0 or last is None:
        return "prospect"
    if last < now - timedelta(days=s.segment_lapsed_days):
        return "lapsed"
    if spend_12m >= s.segment_high_value_rupees:
        return "high_value"
    if orders >= s.segment_repeat_orders:
        return "repeat"
    return "new"


def members(db: Session, business_id: uuid.UUID, store_ids: set[uuid.UUID]) -> list[Member]:
    now = datetime.now(UTC)
    year_ago = now - timedelta(days=365)
    sold = {
        c: (int(n), Decimal(total), Decimal(recent), last)
        for c, n, total, recent, last in db.execute(
            select(
                Sale.customer_id,
                func.count(Sale.id),
                func.sum(Sale.grand_total),
                func.coalesce(func.sum(Sale.grand_total).filter(Sale.sold_at >= year_ago), 0),
                func.max(Sale.sold_at),
            )
            .where(
                Sale.business_id == business_id,
                Sale.customer_id.is_not(None),
                Sale.store_id.in_(store_ids),
            )
            .group_by(Sale.customer_id)
        )
    }
    credited = {
        c: (Decimal(total), Decimal(recent))
        for c, total, recent in db.execute(
            select(
                SaleReturn.customer_id,
                func.sum(SaleReturn.total),
                func.coalesce(
                    func.sum(SaleReturn.total).filter(SaleReturn.issued_at >= year_ago), 0
                ),
            )
            .where(
                SaleReturn.business_id == business_id,
                SaleReturn.customer_id.is_not(None),
                SaleReturn.store_id.in_(store_ids),
            )
            .group_by(SaleReturn.customer_id)
        )
    }
    out: list[Member] = []
    for customer in db.scalars(
        select(Customer)
        .where(Customer.business_id == business_id, Customer.is_active.is_(True))
        .order_by(Customer.name)
    ):
        orders, total, recent, last = sold.get(customer.id, (0, ZERO, ZERO, None))
        back_total, back_recent = credited.get(customer.id, (ZERO, ZERO))
        out.append(
            Member(
                customer=customer,
                segment=classify(orders, last, recent - back_recent, now),
                orders=orders,
                net_spend=total - back_total,
                last_purchase=last,
            )
        )
    return out
