"""Returns, refunds, exchanges and credit notes.

The rules that matter for money:
  * A return refunds what the customer actually PAID for the line (the invoice's line total, after
    any discount), at the GST rate on that invoice, never today's price or rate.
  * Amounts are worked out cumulatively per line, so returning a line in several parts refunds
    exactly the line's total in the end: no paisa is lost or gained to rounding.
  * Nothing can be returned twice, and a sale can never be credited for more than it was worth.
    The sale row is locked while a return is processed, so two tills cannot both return the last
    unit at the same moment.
  * The original invoice is never edited. A credit note (its own gap-free series) records the
    return, and stock goes back through the stock ledger only for goods marked as restocked.
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import AuthContext
from app.core.config import get_settings
from app.models import (
    GstDocument,
    Refund,
    ReturnItem,
    Sale,
    SaleItem,
    SaleReturn,
)
from app.modules.returns.schemas import ReturnIn, ReturnLineIn
from app.modules.sales.schemas import PaymentIn, SaleIn
from app.services import gst, loyalty
from app.services.audit import record_audit
from app.services.inventory import apply_movement
from app.services.invoice_numbers import next_number
from app.services.sales import (
    IST,
    SaleError,
    SaleOptions,
    create_sale_in_transaction,
    price_sale,
)

ZERO = Decimal("0.00")


class ReturnError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class PricedLine:
    item: SaleItem
    quantity: int
    restock: bool
    taxable: Decimal
    cgst: Decimal
    sgst: Decimal
    igst: Decimal
    total: Decimal


@dataclass
class PricedReturn:
    lines: list[PricedLine]
    taxable: Decimal
    cgst: Decimal
    sgst: Decimal
    igst: Decimal
    round_off: Decimal
    total: Decimal
    needs_override: bool
    already_credited: Decimal = ZERO
    details: dict[str, Any] = field(default_factory=dict)


def lock_sale(db: Session, ctx: AuthContext, sale_id: uuid.UUID) -> Sale:
    """Loads the sale and holds a row lock until the transaction ends, so returns queue up."""
    sale = db.execute(
        select(Sale)
        .where(Sale.id == sale_id, Sale.business_id == ctx.business_id)
        .with_for_update()
    ).scalar_one_or_none()
    if sale is None:
        raise ReturnError(404, "Sale not found")
    ctx.require_store(sale.store_id)
    return sale


def returned_quantities(db: Session, sale_item_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    rows = db.execute(
        select(ReturnItem.sale_item_id, func.sum(ReturnItem.quantity))
        .where(ReturnItem.sale_item_id.in_(sale_item_ids))
        .group_by(ReturnItem.sale_item_id)
    ).all()
    return {item_id: int(qty) for item_id, qty in rows}


def _cumulative(amount: Decimal, units: int, of: int) -> Decimal:
    """The share of `amount` that `units` of `of` represent, rounded once. Taking the difference of
    two cumulative shares (rather than rounding each return) makes the parts add up exactly."""
    if units >= of:
        return amount
    return gst.money(amount * units / of)


def _share(amount: Decimal, before: int, after: int, of: int) -> Decimal:
    """The part of a line's `amount` that returning units `before`..`after` of `of` is worth."""
    return _cumulative(amount, after, of) - _cumulative(amount, before, of)


def price_return(
    db: Session, ctx: AuthContext, sale: Sale, lines: list[ReturnLineIn]
) -> PricedReturn:
    """Values a return from the invoice lines. Raises ReturnError if it cannot be made."""
    ids = [ln.sale_item_id for ln in lines]
    if len(set(ids)) != len(ids):
        raise ReturnError(422, "Each invoice line can appear only once in a return")
    items = {
        i.id: i
        for i in db.scalars(
            select(SaleItem).where(SaleItem.sale_id == sale.id, SaleItem.id.in_(ids))
        )
    }
    if len(items) != len(ids):
        raise ReturnError(422, "A line does not belong to this sale")
    already = returned_quantities(db, ids)

    priced: list[PricedLine] = []
    for ln in lines:
        item = items[ln.sale_item_id]
        before = already.get(item.id, 0)
        remaining = item.quantity - before
        if ln.quantity > remaining:
            label = f"{item.product_name} ({item.variant_label})"
            raise ReturnError(
                409,
                f"Only {remaining} of {label} can still be returned"
                if remaining
                else f"{label} has already been returned in full",
            )
        after = before + ln.quantity

        taxable, cgst, sgst, igst = (
            _share(amount, before, after, item.quantity)
            for amount in (item.taxable_value, item.cgst, item.sgst, item.igst)
        )
        priced.append(
            PricedLine(
                item, ln.quantity, ln.restock, taxable, cgst, sgst, igst,
                taxable + cgst + sgst + igst,
            )
        )  # fmt: skip

    taxable = sum((p.taxable for p in priced), ZERO)
    cgst = sum((p.cgst for p in priced), ZERO)
    sgst = sum((p.sgst for p in priced), ZERO)
    igst = sum((p.igst for p in priced), ZERO)
    gross = taxable + cgst + sgst + igst
    total, round_off = gst.round_to_rupee(gross)

    credited = (
        db.scalar(
            select(func.coalesce(func.sum(SaleReturn.total), ZERO)).where(
                SaleReturn.original_sale_id == sale.id
            )
        )
        or ZERO
    )
    cap = sale.grand_total - credited
    if total > cap:  # rounding to the rupee must never refund more than was paid
        total, round_off = cap, cap - gross

    age_days = (datetime.now(UTC) - sale.sold_at).days
    needs_override = age_days > get_settings().return_window_days
    return PricedReturn(
        priced, taxable, cgst, sgst, igst, round_off, total, needs_override, credited
    )


def _find(db: Session, business_id: uuid.UUID, key: uuid.UUID) -> SaleReturn | None:
    return db.scalars(
        select(SaleReturn).where(
            SaleReturn.business_id == business_id, SaleReturn.idempotency_key == key
        )
    ).first()


def _check_split(label: str, rows: list[PaymentIn], expected: Decimal) -> None:
    got = sum((r.amount for r in rows), ZERO)
    if got != expected:
        raise ReturnError(
            422, f"{label} add up to {got} but {expected} is due; they must match exactly"
        )


def exchange_key(return_key: uuid.UUID) -> uuid.UUID:
    return uuid.uuid5(return_key, "exchange")


def process_return(db: Session, ctx: AuthContext, body: ReturnIn) -> tuple[SaleReturn, bool]:
    """Records a return (or exchange) in one transaction. Returns (the return, replayed)."""
    existing = _find(db, ctx.business_id, body.idempotency_key)
    if existing:
        if existing.original_sale_id != body.sale_id:
            raise ReturnError(409, "This idempotency key was already used for a different return")
        return existing, True
    try:
        ret = _process(db, ctx, body)
        db.commit()
        return ret, False
    except IntegrityError:
        db.rollback()
        existing = _find(db, ctx.business_id, body.idempotency_key)
        if existing is None:
            raise
        return existing, True
    except (ReturnError, SaleError):
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


def _process(db: Session, ctx: AuthContext, body: ReturnIn) -> SaleReturn:
    sale = lock_sale(db, ctx, body.sale_id)
    # A concurrent request with the same key may have finished while we waited for the lock.
    again = _find(db, ctx.business_id, body.idempotency_key)
    if again:
        return again
    priced = price_return(db, ctx, sale, body.lines)
    if priced.needs_override and "return:override" not in ctx.permissions:
        raise ReturnError(
            403,
            f"This sale is more than {get_settings().return_window_days} days old: "
            "a manager has to approve the return",
        )

    is_exchange = bool(body.exchange_items)
    if not is_exchange and body.payments:
        raise ReturnError(422, "Payments only apply to an exchange")

    # ---- money: what is credited, what the replacement costs, who owes whom ----
    credit = priced.total
    exchange_total = ZERO
    if is_exchange:
        quote = price_sale(
            db,
            ctx,
            SaleIn(
                idempotency_key=exchange_key(body.idempotency_key),
                store_id=sale.store_id,
                customer_id=sale.customer_id,
                items=body.exchange_items,
                payments=[],
            ),
        )
        exchange_total = quote.grand_total
    applied = min(credit, exchange_total)
    _check_split("The payments", body.payments, exchange_total - applied)
    _check_split("The refunds", body.refunds, credit - applied)

    # ---- the documents ----
    invoice = db.scalars(
        select(GstDocument).where(GstDocument.sale_id == sale.id, GstDocument.doc_type == "invoice")
    ).one()
    issued = datetime.now(UTC)
    fy = gst.financial_year(issued.astimezone(IST).date())
    store_code = invoice.seller["store_code"]
    number = next_number(
        db,
        business_id=ctx.business_id,
        store_id=sale.store_id,
        store_code=store_code,
        doc_type="credit_note",
        financial_year=fy,
    )
    return_id = uuid.uuid4()

    # Goods go back on the shelf first, so an exchange can sell the very unit that came back.
    for p in priced.lines:
        if p.restock:
            apply_movement(
                db,
                business_id=ctx.business_id,
                store_id=sale.store_id,
                variant_id=p.item.variant_id,
                movement_type="return",
                delta=p.quantity,
                user_id=ctx.user.id,
                reason=f"Return {number}",
                reference_type="return",
                reference_id=return_id,
            )

    exchange_sale: Sale | None = None
    if is_exchange:
        exchange_sale = create_sale_in_transaction(
            db,
            ctx,
            SaleIn(
                idempotency_key=exchange_key(body.idempotency_key),
                store_id=sale.store_id,
                customer_id=sale.customer_id,
                items=body.exchange_items,
                payments=body.payments,
            ),
            options=SaleOptions(credit_applied=applied, credit_reference=number),
        )

    ret = SaleReturn(
        id=return_id,
        business_id=ctx.business_id,
        store_id=sale.store_id,
        original_sale_id=sale.id,
        customer_id=sale.customer_id,
        user_id=ctx.user.id,
        idempotency_key=body.idempotency_key,
        return_type="exchange" if is_exchange else "return",
        reason_code=body.reason_code,
        note=body.note.strip() if body.note and body.note.strip() else None,
        issued_at=issued,
        taxable_total=priced.taxable,
        cgst_total=priced.cgst,
        sgst_total=priced.sgst,
        igst_total=priced.igst,
        round_off=priced.round_off,
        total=credit,
        exchange_sale_id=exchange_sale.id if exchange_sale else None,
    )
    db.add(ret)
    db.flush()
    for p in priced.lines:
        db.add(
            ReturnItem(
                return_id=ret.id,
                sale_item_id=p.item.id,
                variant_id=p.item.variant_id,
                line_no=p.item.line_no,
                quantity=p.quantity,
                restocked=p.restock,
                taxable_value=p.taxable,
                cgst=p.cgst,
                sgst=p.sgst,
                igst=p.igst,
                line_total=p.total,
            )
        )
    for r in body.refunds:
        db.add(
            Refund(
                business_id=ctx.business_id,
                return_id=ret.id,
                method=r.method,
                amount=r.amount,
                reference=r.reference.strip() if r.reference else None,
            )
        )
    db.add(
        GstDocument(
            business_id=ctx.business_id,
            store_id=sale.store_id,
            sale_id=sale.id,
            return_id=ret.id,
            doc_type="credit_note",
            number=number,
            financial_year=fy,
            issued_at=issued,
            seller=invoice.seller,
            buyer=invoice.buyer,
        )
    )
    points_back = loyalty.reverse_for_return(
        db, business_id=ctx.business_id, sale=sale, return_id=ret.id, credit_total=credit,
        user_id=ctx.user.id,
    )  # fmt: skip
    record_audit(
        db,
        business_id=ctx.business_id,
        user_id=ctx.user.id,
        action="return.created",
        entity_type="sale_return",
        entity_id=ret.id,
        after={
            "credit_note": number,
            "invoice": invoice.number,
            "total": str(credit),
            "type": ret.return_type,
            "reason": body.reason_code,
            "restocked": [p.quantity for p in priced.lines if p.restock],
            "damaged": [p.quantity for p in priced.lines if not p.restock],
            **({"override": True} if priced.needs_override else {}),
            **({"points_taken_back": points_back} if points_back else {}),
        },
    )
    db.flush()
    return ret
