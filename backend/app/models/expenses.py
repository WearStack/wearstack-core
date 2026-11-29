import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.mixins import UUIDPrimaryKey
from app.models.sales import Total

EXPENSE_CATEGORIES = {
    "rent": "Rent",
    "salaries": "Salaries and wages",
    "utilities": "Electricity, water, internet",
    "marketing": "Marketing and advertising",
    "transport": "Transport and freight",
    "repairs": "Repairs and maintenance",
    "supplies": "Packaging and supplies",
    "fees": "Bank, platform and licence fees",
    "other": "Other",
}


class Expense(UUIDPrimaryKey, Base):
    """A business cost (rent, salaries, ...). Never edited or deleted: a mistake is voided, with a
    reason, and entered again, so the record of what was said stays intact."""

    __tablename__ = "expenses"
    __table_args__ = (
        CheckConstraint("amount > 0", name="positive_amount"),
        CheckConstraint(
            "category IN ('rent','salaries','utilities','marketing','transport','repairs',"
            "'supplies','fees','other')",
            name="category",
        ),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("businesses.id"), index=True)
    store_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stores.id"), index=True)
    expense_date: Mapped[date] = mapped_column(Date, index=True)
    category: Mapped[str] = mapped_column(String(20))
    amount: Mapped[Decimal] = mapped_column(Total)
    description: Mapped[str | None] = mapped_column(String(300))
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    voided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    void_reason: Mapped[str | None] = mapped_column(Text)
