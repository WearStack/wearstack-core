import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.modules.sales.schemas import PaymentIn, SaleLineIn

Amount = Annotated[Decimal, Field(max_digits=12, decimal_places=2)]
Reason = Literal["wrong_size", "defective", "not_as_described", "changed_mind", "other"]


class ReturnLineIn(BaseModel):
    sale_item_id: uuid.UUID
    quantity: int = Field(ge=1, le=10_000)
    # false: the goods are damaged and do not go back on the shelf.
    restock: bool = True


class ReturnIn(BaseModel):
    # Generated once per return by the client; a retry with the same key returns the same return.
    idempotency_key: uuid.UUID
    sale_id: uuid.UUID
    reason_code: Reason
    note: str | None = Field(default=None, max_length=500)
    lines: list[ReturnLineIn] = Field(min_length=1, max_length=200)
    # How the customer is paid back (UPI and card need the reference). For an exchange this is
    # only the part that is still owed after the replacement goods.
    refunds: list[PaymentIn] = Field(default_factory=list, max_length=10)
    # Exchange: replacement goods, and how the customer pays any difference.
    exchange_items: list[SaleLineIn] = Field(default_factory=list, max_length=200)
    payments: list[PaymentIn] = Field(default_factory=list, max_length=10)


class ReturnPreviewIn(BaseModel):
    sale_id: uuid.UUID
    lines: list[ReturnLineIn] = Field(min_length=1, max_length=200)
    exchange_items: list[SaleLineIn] = Field(default_factory=list, max_length=200)


class ReturnLineOut(BaseModel):
    sale_item_id: uuid.UUID
    product_name: str
    variant_label: str
    quantity: int
    restocked: bool
    taxable_value: Amount
    cgst: Amount
    sgst: Amount
    igst: Amount
    line_total: Amount


class RefundOut(BaseModel):
    method: str
    amount: Amount
    reference: str | None


class ReturnOut(BaseModel):
    id: uuid.UUID
    credit_note_number: str
    original_sale_id: uuid.UUID
    original_invoice_number: str
    return_type: str
    reason_code: str
    note: str | None
    issued_at: datetime
    lines: list[ReturnLineOut]
    taxable_total: Amount
    cgst_total: Amount
    sgst_total: Amount
    igst_total: Amount
    round_off: Amount
    total: Amount
    refunds: list[RefundOut]
    exchange_sale_id: uuid.UUID | None
    exchange_invoice_number: str | None
    exchange_total: Amount | None
    replayed: bool = False


class ReturnPreview(BaseModel):
    """What a return would be worth, before anything is recorded."""

    lines: list[ReturnLineOut]
    credit_total: Amount
    round_off: Amount
    exchange_total: Amount | None
    # Positive: the customer still owes this. Negative: the shop owes the customer this.
    balance_due: Amount
    needs_override: bool


class ReturnableLine(BaseModel):
    sale_item_id: uuid.UUID
    product_name: str
    variant_label: str
    sku: str
    quantity_sold: int
    quantity_returned: int
    quantity_returnable: int
    unit_paid: Amount  # what the customer paid per unit, tax-inclusive, after discount
    tax_rate: Amount


class ReturnableSale(BaseModel):
    sale_id: uuid.UUID
    invoice_number: str
    sold_at: datetime
    customer_id: uuid.UUID | None
    customer_name: str | None
    grand_total: Amount
    already_credited: Amount
    past_return_window: bool
    return_window_days: int
    lines: list[ReturnableLine]


class ReturnSummary(BaseModel):
    id: uuid.UUID
    credit_note_number: str
    original_invoice_number: str
    issued_at: datetime
    return_type: str
    total: Amount
