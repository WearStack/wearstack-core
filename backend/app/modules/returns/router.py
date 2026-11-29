import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, require_permission
from app.core.config import get_settings
from app.db.session import get_db
from app.models import (
    Customer,
    GstDocument,
    Refund,
    ReturnItem,
    Sale,
    SaleItem,
    SaleReturn,
)
from app.modules.returns.schemas import (
    RefundOut,
    ReturnableLine,
    ReturnableSale,
    ReturnIn,
    ReturnLineOut,
    ReturnOut,
    ReturnPreview,
    ReturnPreviewIn,
    ReturnSummary,
)
from app.modules.sales.schemas import SaleIn
from app.services.credit_note_pdf import build_credit_note_pdf
from app.services.invoice_pdf import invoice_timestamp
from app.services.returns import (
    ZERO,
    ReturnError,
    lock_sale,
    price_return,
    process_return,
    returned_quantities,
)
from app.services.sales import SaleError, price_sale

router = APIRouter(prefix="/returns", tags=["returns"])


def _invoice(db: Session, sale_id: uuid.UUID) -> GstDocument:
    return db.scalars(
        select(GstDocument).where(GstDocument.sale_id == sale_id, GstDocument.doc_type == "invoice")
    ).one()


def _sale(db: Session, ctx: AuthContext, sale_id: uuid.UUID) -> Sale:
    sale = db.get(Sale, sale_id)
    if sale is None or sale.business_id != ctx.business_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Sale not found")
    ctx.require_store(sale.store_id)
    return sale


def _return(db: Session, ctx: AuthContext, return_id: uuid.UUID) -> SaleReturn:
    ret = db.get(SaleReturn, return_id)
    if ret is None or ret.business_id != ctx.business_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Return not found")
    ctx.require_store(ret.store_id)
    return ret


def _credit_note(db: Session, return_id: uuid.UUID) -> GstDocument:
    return db.scalars(select(GstDocument).where(GstDocument.return_id == return_id)).one()


def _detail(db: Session, ret: SaleReturn, replayed: bool = False) -> ReturnOut:
    rows = db.execute(
        select(ReturnItem, SaleItem)
        .join(SaleItem, SaleItem.id == ReturnItem.sale_item_id)
        .where(ReturnItem.return_id == ret.id)
        .order_by(ReturnItem.line_no)
    ).all()
    refunds = db.scalars(select(Refund).where(Refund.return_id == ret.id).order_by(Refund.method))
    exchange_number = exchange_total = None
    if ret.exchange_sale_id:
        exchange_number = _invoice(db, ret.exchange_sale_id).number
        exchange_total = db.get(Sale, ret.exchange_sale_id).grand_total  # type: ignore[union-attr]
    return ReturnOut(
        id=ret.id,
        credit_note_number=_credit_note(db, ret.id).number,
        original_sale_id=ret.original_sale_id,
        original_invoice_number=_invoice(db, ret.original_sale_id).number,
        return_type=ret.return_type,
        reason_code=ret.reason_code,
        note=ret.note,
        issued_at=ret.issued_at,
        lines=[
            ReturnLineOut(
                sale_item_id=i.id,
                product_name=i.product_name,
                variant_label=i.variant_label,
                quantity=r.quantity,
                restocked=r.restocked,
                taxable_value=r.taxable_value,
                cgst=r.cgst,
                sgst=r.sgst,
                igst=r.igst,
                line_total=r.line_total,
            )
            for r, i in rows
        ],
        taxable_total=ret.taxable_total,
        cgst_total=ret.cgst_total,
        sgst_total=ret.sgst_total,
        igst_total=ret.igst_total,
        round_off=ret.round_off,
        total=ret.total,
        refunds=[
            RefundOut(method=r.method, amount=r.amount, reference=r.reference) for r in refunds
        ],
        exchange_sale_id=ret.exchange_sale_id,
        exchange_invoice_number=exchange_number,
        exchange_total=exchange_total,
        replayed=replayed,
    )


@router.get("/find", response_model=list[ReturnableSale])
def find_sales(
    store_id: uuid.UUID,
    q: str = Query(min_length=2, max_length=60),
    ctx: AuthContext = Depends(require_permission("return:create")),
    db: Session = Depends(get_db),
) -> list[ReturnableSale]:
    """Finds a sale to return against by invoice number, or the customer's name or phone."""
    ctx.require_store(store_id)
    like = f"%{q.strip()}%"
    rows = db.execute(
        select(Sale)
        .join(
            GstDocument,
            (GstDocument.sale_id == Sale.id) & (GstDocument.doc_type == "invoice"),
        )
        .outerjoin(Customer, Customer.id == Sale.customer_id)
        .where(
            Sale.business_id == ctx.business_id,
            Sale.store_id == store_id,
            or_(
                GstDocument.number.ilike(like),
                Customer.name.ilike(like),
                Customer.phone.ilike(like),
            ),
        )
        .order_by(Sale.sold_at.desc())
        .limit(15)
    ).scalars()
    return [_returnable(db, s) for s in rows]


def _returnable(db: Session, sale: Sale) -> ReturnableSale:
    invoice = _invoice(db, sale.id)
    items = list(
        db.scalars(select(SaleItem).where(SaleItem.sale_id == sale.id).order_by(SaleItem.line_no))
    )
    returned = returned_quantities(db, [i.id for i in items])
    credited = sum(
        (
            r
            for r in db.scalars(
                select(SaleReturn.total).where(SaleReturn.original_sale_id == sale.id)
            )
        ),
        ZERO,
    )
    window = get_settings().return_window_days
    customer = db.get(Customer, sale.customer_id) if sale.customer_id else None
    lines = [
        ReturnableLine(
            sale_item_id=i.id,
            product_name=i.product_name,
            variant_label=i.variant_label,
            sku=i.sku,
            quantity_sold=i.quantity,
            quantity_returned=returned.get(i.id, 0),
            quantity_returnable=i.quantity - returned.get(i.id, 0),
            unit_paid=(i.line_total / i.quantity).quantize(ZERO),
            tax_rate=i.tax_rate,
        )
        for i in items
    ]
    return ReturnableSale(
        sale_id=sale.id,
        invoice_number=invoice.number,
        sold_at=sale.sold_at,
        customer_id=sale.customer_id,
        customer_name=customer.name if customer else None,
        grand_total=sale.grand_total,
        already_credited=credited,
        past_return_window=(datetime.now(UTC) - sale.sold_at).days > window,
        return_window_days=window,
        lines=lines,
    )


@router.get("/sale/{sale_id}", response_model=ReturnableSale)
def returnable_sale(
    sale_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("return:create")),
    db: Session = Depends(get_db),
) -> ReturnableSale:
    return _returnable(db, _sale(db, ctx, sale_id))


@router.post("/preview", response_model=ReturnPreview)
def preview(
    body: ReturnPreviewIn,
    ctx: AuthContext = Depends(require_permission("return:create")),
    db: Session = Depends(get_db),
) -> ReturnPreview:
    """What a return is worth, and what is left to pay or refund, before anything is recorded."""
    try:
        sale = lock_sale(db, ctx, body.sale_id)
        priced = price_return(db, ctx, sale, body.lines)
        exchange_total = None
        if body.exchange_items:
            quote = price_sale(
                db,
                ctx,
                SaleIn(
                    idempotency_key=uuid.uuid4(),
                    store_id=sale.store_id,
                    customer_id=sale.customer_id,
                    items=body.exchange_items,
                    payments=[],
                ),
            )
            exchange_total = quote.grand_total
    except (ReturnError, SaleError) as e:
        db.rollback()
        raise HTTPException(e.status, e.message) from None
    db.rollback()  # nothing is written; release the row lock
    return ReturnPreview(
        lines=[
            ReturnLineOut(
                sale_item_id=p.item.id,
                product_name=p.item.product_name,
                variant_label=p.item.variant_label,
                quantity=p.quantity,
                restocked=p.restock,
                taxable_value=p.taxable,
                cgst=p.cgst,
                sgst=p.sgst,
                igst=p.igst,
                line_total=p.total,
            )
            for p in priced.lines
        ],
        credit_total=priced.total,
        round_off=priced.round_off,
        exchange_total=exchange_total,
        balance_due=(exchange_total or ZERO) - priced.total,
        needs_override=priced.needs_override,
    )


@router.post("", response_model=ReturnOut, status_code=status.HTTP_201_CREATED)
def create_return(
    body: ReturnIn,
    response: Response,
    ctx: AuthContext = Depends(require_permission("return:create")),
    db: Session = Depends(get_db),
) -> ReturnOut:
    try:
        ret, replayed = process_return(db, ctx, body)
    except (ReturnError, SaleError) as e:
        raise HTTPException(e.status, e.message) from None
    if replayed:
        response.status_code = status.HTTP_200_OK
    return _detail(db, ret, replayed)


@router.get("", response_model=list[ReturnSummary])
def list_returns(
    store_id: uuid.UUID,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(require_permission("sale:read")),
    db: Session = Depends(get_db),
) -> list[ReturnSummary]:
    ctx.require_store(store_id)
    rows = db.scalars(
        select(SaleReturn)
        .where(SaleReturn.business_id == ctx.business_id, SaleReturn.store_id == store_id)
        .order_by(SaleReturn.issued_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return [
        ReturnSummary(
            id=r.id,
            credit_note_number=_credit_note(db, r.id).number,
            original_invoice_number=_invoice(db, r.original_sale_id).number,
            issued_at=r.issued_at,
            return_type=r.return_type,
            total=r.total,
        )
        for r in rows
    ]


@router.get("/{return_id}", response_model=ReturnOut)
def get_return(
    return_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("sale:read")),
    db: Session = Depends(get_db),
) -> ReturnOut:
    return _detail(db, _return(db, ctx, return_id))


@router.get("/{return_id}/credit-note.pdf")
def credit_note_pdf(
    return_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("sale:read")),
    db: Session = Depends(get_db),
) -> Response:
    ret = _return(db, ctx, return_id)
    doc = _credit_note(db, ret.id)
    sale = db.get(Sale, ret.original_sale_id)
    assert sale is not None
    lines = [
        (r, i)
        for r, i in db.execute(
            select(ReturnItem, SaleItem)
            .join(SaleItem, SaleItem.id == ReturnItem.sale_item_id)
            .where(ReturnItem.return_id == ret.id)
            .order_by(ReturnItem.line_no)
        ).all()
    ]
    refunds = list(db.scalars(select(Refund).where(Refund.return_id == ret.id)))
    exchange_number = _invoice(db, ret.exchange_sale_id).number if ret.exchange_sale_id else None
    invoice = _invoice(db, sale.id)
    pdf = build_credit_note_pdf(
        doc, ret, invoice.number, invoice_timestamp(sale.sold_at), lines, refunds,
        sale.is_interstate, exchange_number,
    )  # fmt: skip
    filename = doc.number.replace("/", "-")
    return Response(
        pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="credit-note-{filename}.pdf"'},
    )
