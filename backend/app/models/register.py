import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.mixins import UUIDPrimaryKey
from app.models.sales import Total


class RegisterSession(UUIDPrimaryKey, Base):
    """One shift of the cash drawer, from the opening float to the closing count. The only row in
    this feature that is ever updated, and only once: when it is closed."""

    __tablename__ = "register_sessions"
    __table_args__ = (
        # A store has at most one open drawer at a time. The database enforces it, so two tills
        # opening at the same moment cannot both succeed.
        Index(
            "uq_register_sessions_open_per_store",
            "store_id",
            unique=True,
            postgresql_where=text("closed_at IS NULL"),
        ),
        CheckConstraint("opening_float >= 0", name="non_negative_float"),
        CheckConstraint("counted_cash IS NULL OR counted_cash >= 0", name="non_negative_count"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("businesses.id"), index=True)
    store_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stores.id"), index=True)
    opened_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    opening_float: Mapped[Decimal] = mapped_column(Total)
    closed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Fixed at closing, so the record of the shift cannot drift if figures are reread later.
    expected_cash: Mapped[Decimal | None] = mapped_column(Total)
    counted_cash: Mapped[Decimal | None] = mapped_column(Total)
    variance: Mapped[Decimal | None] = mapped_column(Total)  # counted minus expected
    close_note: Mapped[str | None] = mapped_column(Text)


class RegisterEntry(UUIDPrimaryKey, Base):
    """Cash put into or taken out of the drawer outside of a sale (change float, a supplier paid
    in cash, ...). Append-only."""

    __tablename__ = "register_entries"
    __table_args__ = (
        CheckConstraint("amount > 0", name="positive_amount"),
        CheckConstraint("kind IN ('pay_in','pay_out')", name="kind"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("businesses.id"), index=True)
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("register_sessions.id"), index=True
    )
    kind: Mapped[str] = mapped_column(String(10))
    amount: Mapped[Decimal] = mapped_column(Total)
    reason: Mapped[str] = mapped_column(String(300))
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
