"""Stock intelligence: what is sitting on the shelf, what is not selling, what sells in which
size and colour, and what to reorder. Every report is a `Report` (see reports.py), so the screen,
CSV and PDF all come from the same data.

How "age" works. The system keeps no per-batch record of when each unit arrived, so an item's age
is measured from the last time it SOLD, or, if it has never sold, from when it first arrived. This
is an honest approximation: it answers "how long has this line been going nowhere?", which is what
buying and markdown decisions need. All figures are net of returns where they count demand."""

import math
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    Expense,
    Inventory,
    Product,
    ProductVariant,
    ReturnItem,
    Sale,
    SaleItem,
    SaleReturn,
    StockMovement,
    Store,
)
from app.models.expenses import EXPENSE_CATEGORIES
from app.services.reports import (
    IST,
    Column,
    Group,
    Report,
    bounds,
    bucket_starts,
    money,
    sales_summary,
)
from app.services.reports import (
    _label as period_label,
)

BANDS = (("0-30 days", 30), ("31-60 days", 60), ("61-90 days", 90), ("Over 90 days", None))


@dataclass
class Stocked:
    store_id: uuid.UUID
    store: str
    variant_id: uuid.UUID
    product: str
    variant: str
    sku: str
    quantity: int
    cost: Decimal


def _label(size: str, colour: str) -> str:
    return " / ".join(x for x in (size, colour) if x) or "Default"


def _stocked(db: Session, business_id: uuid.UUID, store_ids: set[uuid.UUID]) -> list[Stocked]:
    cost = func.coalesce(ProductVariant.cost_price, Product.cost_price, 0)
    rows = db.execute(
        select(
            Store.id, Store.name, ProductVariant.id, Product.name, ProductVariant.size,
            ProductVariant.colour, ProductVariant.sku, Inventory.quantity, cost,
        )
        .join(Inventory, Inventory.store_id == Store.id)
        .join(ProductVariant, ProductVariant.id == Inventory.variant_id)
        .join(Product, Product.id == ProductVariant.product_id)
        .where(
            Store.business_id == business_id, Store.id.in_(store_ids), Inventory.quantity > 0,
            ProductVariant.is_active.is_(True), Product.is_active.is_(True),
        )
        .order_by(Store.name, Product.name, ProductVariant.size, ProductVariant.colour)
    ).all()  # fmt: skip
    return [
        Stocked(r[0], r[1], r[2], r[3], _label(r[4], r[5]), r[6], r[7], Decimal(r[8])) for r in rows
    ]


def _last_sold(
    db: Session, business_id: uuid.UUID, store_ids: set[uuid.UUID]
) -> dict[tuple[uuid.UUID, uuid.UUID], datetime]:
    return {
        (s, v): at
        for s, v, at in db.execute(
            select(Sale.store_id, SaleItem.variant_id, func.max(Sale.sold_at))
            .join(Sale, Sale.id == SaleItem.sale_id)
            .where(Sale.business_id == business_id, Sale.store_id.in_(store_ids))
            .group_by(Sale.store_id, SaleItem.variant_id)
        )
    }


def _first_arrival(
    db: Session, business_id: uuid.UUID, store_ids: set[uuid.UUID]
) -> dict[tuple[uuid.UUID, uuid.UUID], datetime]:
    return {
        (s, v): at
        for s, v, at in db.execute(
            select(
                StockMovement.store_id, StockMovement.variant_id, func.min(StockMovement.created_at)
            )
            .where(
                StockMovement.business_id == business_id,
                StockMovement.store_id.in_(store_ids),
                StockMovement.quantity_delta > 0,
            )
            .group_by(StockMovement.store_id, StockMovement.variant_id)
        )
    }


def _days_since(moment: datetime, today: date) -> int:
    return max(0, (today - moment.astimezone(IST).date()).days)


def _age(
    item: Stocked,
    sold: dict[tuple[uuid.UUID, uuid.UUID], datetime],
    arrived: dict[tuple[uuid.UUID, uuid.UUID], datetime],
    today: date,
) -> tuple[int, datetime | None, bool]:
    """(age in days, last sold, has ever sold)."""
    key = (item.store_id, item.variant_id)
    last = sold.get(key)
    basis = last or arrived.get(key)
    return (_days_since(basis, today) if basis else 0), last, last is not None


def _band(age: int) -> str:
    for name, upper in BANDS:
        if upper is None or age <= upper:
            return name
    return BANDS[-1][0]  # unreachable: the last band has no upper limit


def _shown(last: datetime | None) -> str:
    return last.astimezone(IST).date().isoformat() if last else "Never sold"


def stock_ageing(db: Session, business_id: uuid.UUID, store_ids: set[uuid.UUID]) -> Report:
    today = datetime.now(IST).date()
    sold, arrived = (
        _last_sold(db, business_id, store_ids),
        _first_arrival(db, business_id, store_ids),
    )
    rows: list[dict[str, Any]] = []
    by_band: dict[str, list[Any]] = {name: [0, Decimal(0)] for name, _ in BANDS}
    for item in _stocked(db, business_id, store_ids):
        age, last, _ = _age(item, sold, arrived, today)
        value = item.cost * item.quantity
        band = _band(age)
        by_band[band][0] += item.quantity
        by_band[band][1] += value
        rows.append({
            "store": item.store, "product": item.product, "variant": item.variant, "sku": item.sku,
            "quantity": item.quantity, "value": money(value), "last_sold": _shown(last),
            "age": age, "band": band,
        })  # fmt: skip
    rows.sort(key=lambda r: (-r["age"], r["product"]))
    return Report(
        title="Stock ageing",
        columns=[
            Column("store", "Store"),
            Column("product", "Product"),
            Column("variant", "Variant"),
            Column("sku", "SKU"),
            Column("quantity", "On hand", "int"),
            Column("value", "Value at cost", "money"),
            Column("last_sold", "Last sold"),
            Column("age", "Age (days)", "int"),
            Column("band", "Band"),
        ],  # fmt: skip
        rows=rows,
        totals={
            "store": "Total",
            "quantity": sum(r["quantity"] for r in rows),
            "value": money(sum((Decimal(r["value"]) for r in rows), Decimal(0))),
        },
        meta={
            "bands": [
                {"band": name, "units": by_band[name][0], "value": money(by_band[name][1])}
                for name, _ in BANDS
            ],
            "note": "Age is the days since the line last sold, or since it first arrived if it "
            "has never sold. Value is at cost.",
        },
    )


def dead_stock(db: Session, business_id: uuid.UUID, store_ids: set[uuid.UUID], days: int) -> Report:
    """Stock on hand with no sale for `days` days (and not newly arrived)."""
    today = datetime.now(IST).date()
    sold, arrived = (
        _last_sold(db, business_id, store_ids),
        _first_arrival(db, business_id, store_ids),
    )
    rows: list[dict[str, Any]] = []
    for item in _stocked(db, business_id, store_ids):
        age, last, _ = _age(item, sold, arrived, today)
        if age < days:
            continue
        rows.append({
            "store": item.store, "product": item.product, "variant": item.variant,
            "sku": item.sku, "quantity": item.quantity,
            "value": money(item.cost * item.quantity), "last_sold": _shown(last), "age": age,
        })  # fmt: skip
    rows.sort(key=lambda r: (-Decimal(r["value"]), r["product"]))
    tied = sum((Decimal(r["value"]) for r in rows), Decimal(0))
    return Report(
        title=f"Dead stock (no sale for {days}+ days)",
        columns=[
            Column("store", "Store"),
            Column("product", "Product"),
            Column("variant", "Variant"),
            Column("sku", "SKU"),
            Column("quantity", "On hand", "int"),
            Column("value", "Cash tied up (cost)", "money"),
            Column("last_sold", "Last sold"),
            Column("age", "Days idle", "int"),
        ],  # fmt: skip
        rows=rows,
        totals={
            "store": "Total",
            "quantity": sum(r["quantity"] for r in rows),
            "value": money(tied),
        },
        meta={
            "lines": len(rows),
            "tied_up": money(tied),
            "note": "Lines with stock on hand and no sale in the period, biggest cash first. "
            "Consider a markdown, a bundle, or returning them to the supplier.",
        },
    )


def _net_units(
    db: Session, business_id: uuid.UUID, store_ids: set[uuid.UUID], lo: datetime, hi: datetime
) -> dict[tuple[uuid.UUID, uuid.UUID], int]:
    """Units sold minus units returned in the window, per (store, variant)."""
    out: dict[tuple[uuid.UUID, uuid.UUID], int] = {}
    for s, v, n in db.execute(
        select(Sale.store_id, SaleItem.variant_id, func.sum(SaleItem.quantity))
        .join(Sale, Sale.id == SaleItem.sale_id)
        .where(
            Sale.business_id == business_id, Sale.store_id.in_(store_ids),
            Sale.sold_at >= lo, Sale.sold_at < hi,
        )
        .group_by(Sale.store_id, SaleItem.variant_id)
    ):  # fmt: skip
        out[(s, v)] = int(n)
    for s, v, n in db.execute(
        select(SaleReturn.store_id, ReturnItem.variant_id, func.sum(ReturnItem.quantity))
        .join(SaleReturn, SaleReturn.id == ReturnItem.return_id)
        .where(
            SaleReturn.business_id == business_id, SaleReturn.store_id.in_(store_ids),
            SaleReturn.issued_at >= lo, SaleReturn.issued_at < hi,
        )
        .group_by(SaleReturn.store_id, ReturnItem.variant_id)
    ):  # fmt: skip
        out[(s, v)] = out.get((s, v), 0) - int(n)
    return out


def size_colour(
    db: Session, business_id: uuid.UUID, store_ids: set[uuid.UUID], start: date, end: date
) -> Report:
    """Which sizes and colours actually sell (net of returns)."""
    lo, hi = bounds(start, end)
    agg: dict[tuple[str, str], list[Decimal]] = {}

    def add(kind: str, name: str, units: int, revenue: Decimal) -> None:
        cell = agg.setdefault((kind, name or "(none)"), [Decimal(0), Decimal(0)])
        cell[0] += units
        cell[1] += revenue

    for size, colour, n, rev in db.execute(
        select(ProductVariant.size, ProductVariant.colour, func.sum(SaleItem.quantity),
               func.sum(SaleItem.line_total))
        .join(Sale, Sale.id == SaleItem.sale_id)
        .join(ProductVariant, ProductVariant.id == SaleItem.variant_id)
        .where(Sale.business_id == business_id, Sale.store_id.in_(store_ids),
               Sale.sold_at >= lo, Sale.sold_at < hi)
        .group_by(ProductVariant.size, ProductVariant.colour)
    ):  # fmt: skip
        add("Size", size, int(n), Decimal(rev))
        add("Colour", colour, int(n), Decimal(rev))
    for size, colour, n, rev in db.execute(
        select(ProductVariant.size, ProductVariant.colour, func.sum(ReturnItem.quantity),
               func.sum(ReturnItem.line_total))
        .join(SaleReturn, SaleReturn.id == ReturnItem.return_id)
        .join(ProductVariant, ProductVariant.id == ReturnItem.variant_id)
        .where(SaleReturn.business_id == business_id, SaleReturn.store_id.in_(store_ids),
               SaleReturn.issued_at >= lo, SaleReturn.issued_at < hi)
        .group_by(ProductVariant.size, ProductVariant.colour)
    ):  # fmt: skip
        add("Size", size, -int(n), -Decimal(rev))
        add("Colour", colour, -int(n), -Decimal(rev))

    totals = {
        k: sum((v[0] for (kind, _), v in agg.items() if kind == k), Decimal(0))
        for k in ("Size", "Colour")
    }
    rows = []
    for (kind, name), (units, revenue) in sorted(
        agg.items(), key=lambda kv: (kv[0][0] != "Size", -kv[1][0], kv[0][1])
    ):
        share = units / totals[kind] * 100 if totals[kind] > 0 else Decimal(0)
        rows.append({
            "dimension": kind, "value": name, "units": int(units), "revenue": money(revenue),
            "share": f"{share:.1f}",
        })  # fmt: skip
    return Report(
        title="Sales by size and colour",
        columns=[
            Column("dimension", "By"),
            Column("value", "Size / colour"),
            Column("units", "Net units sold", "int"),
            Column("revenue", "Net revenue (incl. GST)", "money"),
            Column("share", "Share of units %", "percent"),
        ],  # fmt: skip
        rows=rows,
        meta={
            "note": "Units and revenue are net of returns. Use it to buy the sizes and colours "
            "that actually sell."
        },
    )


def reorder_suggestions(
    db: Session, business_id: uuid.UUID, store_ids: set[uuid.UUID], days: int, cover: int
) -> Report:
    """From each line's recent sales per day, how much to order to last `cover` days.
    A suggestion only: nothing is ordered."""
    now = datetime.now(IST)
    today = now.date()
    lo, hi = bounds(today - timedelta(days=days - 1), today)
    net = _net_units(db, business_id, store_ids, lo, hi)
    cost = func.coalesce(ProductVariant.cost_price, Product.cost_price, 0)
    on_hand = {
        (s, v): int(q)
        for s, v, q in db.execute(
            select(Inventory.store_id, Inventory.variant_id, Inventory.quantity).where(
                Inventory.business_id == business_id, Inventory.store_id.in_(store_ids)
            )
        )
    }
    info = {
        v: (name, _label(size, colour), sku, Decimal(c))
        for v, name, size, colour, sku, c in db.execute(
            select(ProductVariant.id, Product.name, ProductVariant.size, ProductVariant.colour,
                   ProductVariant.sku, cost)
            .join(Product, Product.id == ProductVariant.product_id)
            .where(ProductVariant.business_id == business_id, ProductVariant.is_active.is_(True),
                   Product.is_active.is_(True))
        )
    }  # fmt: skip
    store_names = dict(
        db.execute(select(Store.id, Store.name).where(Store.id.in_(store_ids))).all()
    )
    rows: list[dict[str, Any]] = []
    for (store, variant), units in net.items():
        if units <= 0 or variant not in info:
            continue
        per_day = Decimal(units) / days
        have = on_hand.get((store, variant), 0)
        suggested = max(0, math.ceil(per_day * cover) - have)
        if suggested == 0:
            continue
        name, label, sku, unit_cost = info[variant]
        rows.append({
            "store": store_names[store], "product": name, "variant": label, "sku": sku,
            "on_hand": have, "sold": units, "per_day": f"{per_day:.2f}",
            "days_left": f"{Decimal(have) / per_day:.0f}", "suggested": suggested,
            "cost": money(unit_cost * suggested), "_left": Decimal(have) / per_day,
        })  # fmt: skip
    rows.sort(key=lambda r: (r["_left"], r["product"]))
    for r in rows:
        del r["_left"]
    return Report(
        title=f"Reorder suggestions (cover {cover} days, from the last {days} days of sales)",
        columns=[
            Column("store", "Store"),
            Column("product", "Product"),
            Column("variant", "Variant"),
            Column("sku", "SKU"),
            Column("on_hand", "On hand", "int"),
            Column("sold", f"Sold ({days}d, net)", "int"),
            Column("per_day", "Per day"),
            Column("days_left", "Days of stock left", "int"),
            Column("suggested", "Suggested order", "int"),
            Column("cost", "Estimated cost", "money"),
        ],  # fmt: skip
        rows=rows,
        totals={
            "store": "Total",
            "suggested": sum(r["suggested"] for r in rows),
            "cost": money(sum((Decimal(r["cost"]) for r in rows), Decimal(0))),
        },
        meta={
            "note": "Suggested order = sales per day x cover days - stock on hand. Review before "
            "ordering: it does not know about seasons, promotions or supplier minimums."
        },
    )


def profit_loss(
    db: Session,
    business_id: uuid.UUID,
    store_ids: set[uuid.UUID],
    start: date,
    end: date,
    group: Group,
) -> Report:
    """Net sales (before GST) minus the cost of goods is the gross margin; minus the expenses
    recorded in the period is the net profit. Sales and costs are net of returns, voided
    expenses are left out, and GST is not income so it is not counted."""
    sales = sales_summary(db, business_id, store_ids, start, end, group)
    starts = bucket_starts(start, end, group)
    spent: dict[date, Decimal] = {d: Decimal(0) for d in starts}
    by_category: dict[str, Decimal] = {}
    for when, category, amount in db.execute(
        select(Expense.expense_date, Expense.category, func.sum(Expense.amount))
        .where(
            Expense.business_id == business_id, Expense.store_id.in_(store_ids),
            Expense.voided_at.is_(None), Expense.expense_date >= start, Expense.expense_date <= end,
        )
        .group_by(Expense.expense_date, Expense.category)
    ):  # fmt: skip
        bucket = max(d for d in starts if d <= when)
        spent[bucket] += Decimal(amount)
        by_category[category] = by_category.get(category, Decimal(0)) + Decimal(amount)

    labelled = {period_label(d, group): spent[d] for d in starts}
    rows: list[dict[str, Any]] = []
    t_sales = t_cost = t_exp = Decimal(0)
    for r in sales.rows:
        taxable, cost, exp = Decimal(r["taxable"]), Decimal(r["cost"]), labelled[r["period"]]
        margin = taxable - cost
        rows.append({
            "period": r["period"], "sales": money(taxable), "cost": money(cost),
            "margin": money(margin), "expenses": money(exp), "profit": money(margin - exp),
        })  # fmt: skip
        t_sales, t_cost, t_exp = t_sales + taxable, t_cost + cost, t_exp + exp
    profit = t_sales - t_cost - t_exp
    return Report(
        title="Profit and loss",
        columns=[
            Column("period", "Period"),
            Column("sales", "Net sales (before GST)", "money"),
            Column("cost", "Cost of goods", "money"),
            Column("margin", "Gross margin", "money"),
            Column("expenses", "Expenses", "money"),
            Column("profit", "Net profit", "money"),
        ],  # fmt: skip
        rows=rows,
        totals={
            "period": "Total",
            "sales": money(t_sales),
            "cost": money(t_cost),
            "margin": money(t_sales - t_cost),
            "expenses": money(t_exp),
            "profit": money(profit),
        },  # fmt: skip
        meta={
            "profit_percent": f"{(profit / t_sales * 100):.1f}" if t_sales else "0.0",
            "by_category": [
                {"category": EXPENSE_CATEGORIES[c], "amount": money(a)}
                for c, a in sorted(by_category.items(), key=lambda kv: -kv[1])
            ],
            "lines_without_cost": sales.meta.get("lines_without_cost", 0),
            "note": "Net sales exclude GST and are net of returns. Voided expenses are left out. "
            "Cost of goods uses the cost recorded on each sale: if a product has no cost price "
            "the profit is overstated.",
        },
    )
