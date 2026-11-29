import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.mixins import UUIDPrimaryKey
from app.models.sales import Total

RETURN_REASONS = ("wrong_size", "defective", "not_as_described", "changed_mind", "other")


class SaleReturn(UUIDPrimaryKey, Base):
    """A return or exchange against one sale. Append-only, like the sale it corrects: the original
    invoice is never edited. The credit note (a gst_documents row) is the legal document."""

    __tablename__ = "sale_returns"
    __table_args__ = (
        UniqueConstraint("business_id", "idempotency_key", name="uq_sale_returns_idempotency_key"),
        CheckConstraint("return_type IN ('return','exchange')", name="type"),
        CheckConstraint(
            "reason_code IN ('wrong_size','defective','not_as_described','changed_mind','other')",
            name="reason",
        ),
        CheckConstraint("total >= 0", name="non_negative_total"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("businesses.id"), index=True)
    store_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stores.id"), index=True)
    original_sale_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("sales.id"), index=True)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("customers.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    idempotency_key: Mapped[uuid.UUID] = mapped_column(Uuid)
    return_type: Mapped[str] = mapped_column(String(10))
    reason_code: Mapped[str] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text)
    issued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    # The credit note's value: tax-inclusive, rounded to the rupee, with the round-off shown.
    taxable_total: Mapped[Decimal] = mapped_column(Total)
    cgst_total: Mapped[Decimal] = mapped_column(Total)
    sgst_total: Mapped[Decimal] = mapped_column(Total)
    igst_total: Mapped[Decimal] = mapped_column(Total)
    round_off: Mapped[Decimal] = mapped_column(Total)
    total: Mapped[Decimal] = mapped_column(Total)
    exchange_sale_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("sales.id"))


class ReturnItem(UUIDPrimaryKey, Base):
    __tablename__ = "return_items"
    __table_args__ = (CheckConstraint("quantity > 0", name="positive_quantity"),)

    return_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("sale_returns.id"), index=True)
    sale_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("sale_items.id"), index=True)
    variant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("product_variants.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    quantity: Mapped[int] = mapped_column(Integer)
    restocked: Mapped[bool] = mapped_column(Boolean)  # false: damaged, not back on the shelf
    taxable_value: Mapped[Decimal] = mapped_column(Total)
    cgst: Mapped[Decimal] = mapped_column(Total)
    sgst: Mapped[Decimal] = mapped_column(Total)
    igst: Mapped[Decimal] = mapped_column(Total)
    line_total: Mapped[Decimal] = mapped_column(Total)  # refunded for this line (tax-inclusive)


class Refund(UUIDPrimaryKey, Base):
    """Money handed back to the customer for a return."""

    __tablename__ = "refunds"
    __table_args__ = (
        CheckConstraint("amount > 0", name="positive_amount"),
        CheckConstraint("method IN ('cash','upi','card')", name="method"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("businesses.id"), index=True)
    return_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("sale_returns.id"), index=True)
    method: Mapped[str] = mapped_column(String(10))
    amount: Mapped[Decimal] = mapped_column(Total)
    reference: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
