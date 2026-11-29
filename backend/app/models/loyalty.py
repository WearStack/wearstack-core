import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.mixins import UUIDPrimaryKey


class LoyaltyEntry(UUIDPrimaryKey, Base):
    """One change to a customer's points. Append-only, like the stock ledger: the balance is the
    sum of the entries, so it can always be explained and never silently edited.

    kind: earn (a sale), redeem (points used to pay), reverse (earned points taken back because
    goods were returned), adjust (a manager's correction, with a reason)."""

    __tablename__ = "loyalty_ledger"
    __table_args__ = (
        CheckConstraint("points <> 0", name="non_zero_points"),
        CheckConstraint("kind IN ('earn','redeem','reverse','adjust')", name="kind"),
        # A sale earns once and a return reverses once, however often a request is retried.
        Index(
            "uq_loyalty_earn_per_sale",
            "sale_id",
            unique=True,
            postgresql_where=text("kind = 'earn'"),
        ),
        Index(
            "uq_loyalty_reverse_per_return",
            "return_id",
            unique=True,
            postgresql_where=text("kind = 'reverse'"),
        ),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("businesses.id"), index=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("customers.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))
    points: Mapped[int] = mapped_column(Integer)  # positive adds, negative removes
    balance_after: Mapped[int] = mapped_column(Integer)
    sale_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("sales.id"))
    return_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("sale_returns.id"))
    note: Mapped[str | None] = mapped_column(String(300))
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
