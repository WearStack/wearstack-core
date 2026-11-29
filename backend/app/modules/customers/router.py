import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, require_permission
from app.db.session import get_db
from app.models import Customer, GstDocument, ReturnItem, Sale, SaleItem, SaleReturn
from app.services.audit import record_audit
from app.services.consent import log_consent

router = APIRouter(prefix="/customers", tags=["customers"])


class CustomerIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    phone: str | None = Field(default=None, pattern=r"^\+?\d{7,15}$")
    email: EmailStr | None = None
    gstin: str | None = Field(default=None, pattern=r"^\d{2}[A-Z0-9]{13}$")
    state_code: str | None = Field(default=None, pattern=r"^\d{2}$")
    # Only true if the customer actually agreed to receive marketing messages.
    marketing_consent: bool = False


class CustomerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    phone: str | None = Field(default=None, pattern=r"^\+?\d{7,15}$")
    email: EmailStr | None = None
    gstin: str | None = Field(default=None, pattern=r"^\d{2}[A-Z0-9]{13}$")
    state_code: str | None = Field(default=None, pattern=r"^\d{2}$")
    marketing_consent: bool | None = None
    is_active: bool | None = None


class CustomerOut(BaseModel):
    id: uuid.UUID
    name: str
    phone: str | None
    email: str | None
    gstin: str | None
    state_code: str | None
    marketing_consent: bool
    is_active: bool

    model_config = {"from_attributes": True}


def _get(db: Session, ctx: AuthContext, customer_id: uuid.UUID) -> Customer:
    c = db.get(Customer, customer_id)
    if c is None or c.business_id != ctx.business_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Customer not found")
    return c


@router.get("", response_model=list[CustomerOut])
def list_customers(
    q: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(require_permission("customer:read")),
    db: Session = Depends(get_db),
) -> Any:
    stmt = select(Customer).where(Customer.business_id == ctx.business_id)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Customer.name.ilike(like), Customer.phone.ilike(like)))
    return db.scalars(stmt.order_by(Customer.name).limit(limit).offset(offset)).all()


@router.post("", response_model=CustomerOut, status_code=status.HTTP_201_CREATED)
def create_customer(
    body: CustomerIn,
    ctx: AuthContext = Depends(require_permission("customer:write")),
    db: Session = Depends(get_db),
) -> Any:
    data = body.model_dump()
    customer = Customer(
        business_id=ctx.business_id,
        consent_at=datetime.now(UTC) if body.marketing_consent else None,
        **data,
    )
    db.add(customer)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A customer with this phone exists") from None
    if customer.marketing_consent:
        log_consent(
            db, business_id=ctx.business_id, customer_id=customer.id, granted=True,
            source="created", user_id=ctx.user.id,
        )  # fmt: skip
    record_audit(
        db,
        business_id=ctx.business_id,
        user_id=ctx.user.id,
        action="customer.created",
        entity_type="customer",
        entity_id=customer.id,
        after={"name": customer.name, "marketing_consent": customer.marketing_consent},
    )
    db.commit()
    return customer


@router.patch("/{customer_id}", response_model=CustomerOut)
def update_customer(
    customer_id: uuid.UUID,
    body: CustomerUpdate,
    ctx: AuthContext = Depends(require_permission("customer:write")),
    db: Session = Depends(get_db),
) -> Any:
    customer = _get(db, ctx, customer_id)
    changes = body.model_dump(exclude_unset=True)
    before = {k: str(getattr(customer, k)) for k in changes}
    if (
        "marketing_consent" in changes
        and changes["marketing_consent"] != customer.marketing_consent
    ):
        customer.consent_at = datetime.now(UTC) if changes["marketing_consent"] else None
        log_consent(
            db, business_id=ctx.business_id, customer_id=customer.id,
            granted=bool(changes["marketing_consent"]), source="updated", user_id=ctx.user.id,
        )  # fmt: skip
    for field, value in changes.items():
        setattr(customer, field, value)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A customer with this phone exists") from None
    record_audit(
        db,
        business_id=ctx.business_id,
        user_id=ctx.user.id,
        action="customer.updated",
        entity_type="customer",
        entity_id=customer.id,
        before=before,
        after={k: str(v) for k, v in changes.items()},
    )
    db.commit()
    return customer


class HistoryLine(BaseModel):
    product_name: str
    variant_label: str
    quantity: int
    quantity_returned: int
    line_total: Decimal


class HistoryPurchase(BaseModel):
    sale_id: uuid.UUID
    invoice_number: str
    sold_at: datetime
    total: Decimal
    returned_total: Decimal
    lines: list[HistoryLine]


class HistoryReturn(BaseModel):
    return_id: uuid.UUID
    credit_note_number: str
    original_invoice_number: str
    issued_at: datetime
    return_type: str
    total: Decimal


class HistorySummary(BaseModel):
    orders: int
    billed_total: Decimal
    returned_total: Decimal
    net_spend: Decimal
    average_order: Decimal
    first_purchase: datetime | None
    last_purchase: datetime | None


class CustomerHistory(BaseModel):
    customer: CustomerOut
    summary: HistorySummary
    purchases: list[HistoryPurchase]
    returns: list[HistoryReturn]


@router.get("/{customer_id}/history", response_model=CustomerHistory)
def history(
    customer_id: uuid.UUID,
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(require_permission("customer:read")),
    db: Session = Depends(get_db),
) -> CustomerHistory:
    """What this customer has bought and returned, in the stores the viewer works in."""
    if "sale:read" not in ctx.permissions:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission to view sales")
    customer = _get(db, ctx, customer_id)
    mine = (
        Sale.business_id == ctx.business_id,
        Sale.customer_id == customer.id,
        Sale.store_id.in_(ctx.store_ids),
    )
    orders, billed, first, last = db.execute(
        select(
            func.count(Sale.id),
            func.coalesce(func.sum(Sale.grand_total), 0),
            func.min(Sale.sold_at),
            func.max(Sale.sold_at),
        ).where(*mine)
    ).one()
    returned = db.scalar(
        select(func.coalesce(func.sum(SaleReturn.total), 0)).where(
            SaleReturn.business_id == ctx.business_id,
            SaleReturn.customer_id == customer.id,
            SaleReturn.store_id.in_(ctx.store_ids),
        )
    )
    billed, returned = Decimal(billed), Decimal(returned or 0)
    net = billed - returned
    sales = list(
        db.scalars(
            select(Sale).where(*mine).order_by(Sale.sold_at.desc()).limit(limit).offset(offset)
        )
    )
    sale_ids = [x.id for x in sales]
    invoices = {
        d.sale_id: d.number
        for d in db.scalars(
            select(GstDocument).where(
                GstDocument.sale_id.in_(sale_ids), GstDocument.doc_type == "invoice"
            )
        )
    }
    items = db.scalars(
        select(SaleItem).where(SaleItem.sale_id.in_(sale_ids)).order_by(SaleItem.line_no)
    ).all()
    item_returned = dict(
        db.execute(
            select(ReturnItem.sale_item_id, func.sum(ReturnItem.quantity))
            .where(ReturnItem.sale_item_id.in_([i.id for i in items]))
            .group_by(ReturnItem.sale_item_id)
        ).all()
    )
    sale_returned = dict(
        db.execute(
            select(SaleReturn.original_sale_id, func.sum(SaleReturn.total))
            .where(SaleReturn.original_sale_id.in_(sale_ids))
            .group_by(SaleReturn.original_sale_id)
        ).all()
    )
    purchases = [
        HistoryPurchase(
            sale_id=x.id,
            invoice_number=invoices[x.id],
            sold_at=x.sold_at,
            total=x.grand_total,
            returned_total=sale_returned.get(x.id, Decimal("0.00")),
            lines=[
                HistoryLine(
                    product_name=i.product_name,
                    variant_label=i.variant_label,
                    quantity=i.quantity,
                    quantity_returned=int(item_returned.get(i.id, 0)),
                    line_total=i.line_total,
                )
                for i in items
                if i.sale_id == x.id
            ],
        )
        for x in sales
    ]
    credit_rows = db.execute(
        select(SaleReturn, GstDocument.number)
        .join(GstDocument, GstDocument.return_id == SaleReturn.id)
        .where(
            SaleReturn.business_id == ctx.business_id,
            SaleReturn.customer_id == customer.id,
            SaleReturn.store_id.in_(ctx.store_ids),
        )
        .order_by(SaleReturn.issued_at.desc())
        .limit(limit)
    ).all()
    original_numbers = {
        d.sale_id: d.number
        for d in db.scalars(
            select(GstDocument).where(
                GstDocument.sale_id.in_([r.original_sale_id for r, _ in credit_rows]),
                GstDocument.doc_type == "invoice",
            )
        )
    }
    return CustomerHistory(
        customer=CustomerOut.model_validate(customer),
        summary=HistorySummary(
            orders=int(orders),
            billed_total=billed,
            returned_total=returned,
            net_spend=net,
            average_order=(net / orders).quantize(Decimal("0.01")) if orders else Decimal("0.00"),
            first_purchase=first,
            last_purchase=last,
        ),
        purchases=purchases,
        returns=[
            HistoryReturn(
                return_id=r.id,
                credit_note_number=number,
                original_invoice_number=original_numbers[r.original_sale_id],
                issued_at=r.issued_at,
                return_type=r.return_type,
                total=r.total,
            )
            for r, number in credit_rows
        ],
    )
