"""Stock intelligence: ageing, dead stock, size/colour mix and reorder suggestions."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.db.session import SessionLocal
from app.models import Inventory, StockMovement
from tests.test_reports import insert_sale
from tests.test_returns import do_return, return_body, sell
from tests.test_sales import shop, stock  # noqa: F401

NOW = datetime.now(UTC)


def days_ago(n: int) -> datetime:
    return NOW - timedelta(days=n)


def old_stock(
    client: TestClient, owner: dict[str, str], variant_id: str, qty: int, when: datetime
) -> None:
    """Stock that arrived in the past (the API can only receive stock 'now')."""
    me = client.get("/auth/me", headers=owner).json()
    store = client.get("/stores", headers=owner).json()[0]["id"]
    with SessionLocal() as db:
        db.add(
            Inventory(
                variant_id=uuid.UUID(variant_id), store_id=uuid.UUID(store),
                business_id=uuid.UUID(me["business_id"]), quantity=qty,
            )
        )  # fmt: skip
        db.add(
            StockMovement(
                business_id=uuid.UUID(me["business_id"]), store_id=uuid.UUID(store),
                variant_id=uuid.UUID(variant_id), movement_type="opening", quantity_delta=qty,
                balance_after=qty, user_id=uuid.UUID(me["id"]), created_at=when,
            )
        )  # fmt: skip
        db.commit()


def open_stock(
    client: TestClient, owner: dict[str, str], store: str, variant: str, qty: int
) -> None:
    body = {"store_id": store, "variant_id": variant, "kind": "opening", "quantity": qty}
    assert client.post("/inventory/movements", headers=owner, json=body).status_code == 201


@pytest.fixture
def lines(client: TestClient, owner: dict[str, str], make_product: Any) -> dict[str, Any]:
    """Four variants at cost 400, in different states of health."""
    p = make_product(name="Alpha", price="1000.00", cost_price="400.00")
    q = make_product(name="Beta", price="1000.00", cost_price="400.00")
    a, b = p["variants"]
    c, d = q["variants"]
    old_stock(client, owner, a["id"], 5, days_ago(200))  # sold 100 days ago
    insert_sale(client, owner, a, "Alpha", days_ago(100))
    old_stock(client, owner, b["id"], 3, days_ago(200))  # sold 10 days ago
    insert_sale(client, owner, b, "Alpha", days_ago(10))
    old_stock(client, owner, c["id"], 2, days_ago(45))  # never sold, arrived 45 days ago
    store = client.get("/stores", headers=owner).json()[0]["id"]
    open_stock(client, owner, store, d["id"], 4)  # never sold, arrived today
    return {"a": a, "b": b, "c": c, "d": d}


def report(client: TestClient, who: dict[str, str], name: str, **params: Any) -> Any:
    res = client.get(f"/reports/{name}", headers=who, params=params)
    assert res.status_code == 200, res.text
    return res.json()


def test_stock_ageing_bands(
    client: TestClient, owner: dict[str, str], lines: dict[str, Any]
) -> None:
    r = report(client, owner, "stock-ageing")
    by_sku = {row["sku"]: row for row in r["rows"]}
    a, b, c, d = (by_sku[lines[k]["sku"]] for k in "abcd")
    assert (a["age"], a["band"], a["quantity"], a["value"]) == (100, "Over 90 days", 5, "2000.00")
    assert (b["age"], b["band"]) == (10, "0-30 days")
    assert (c["age"], c["band"], c["last_sold"]) == (45, "31-60 days", "Never sold")
    assert (d["age"], d["band"]) == (0, "0-30 days")
    assert [row["age"] for row in r["rows"]] == [100, 45, 10, 0]  # oldest first
    bands = {x["band"]: (x["units"], x["value"]) for x in r["meta"]["bands"]}
    assert bands == {
        "0-30 days": (7, "2800.00"), "31-60 days": (2, "800.00"),
        "61-90 days": (0, "0.00"), "Over 90 days": (5, "2000.00"),
    }  # fmt: skip
    assert r["totals"]["quantity"] == 14 and r["totals"]["value"] == "5600.00"
    assert r["start"] is None  # an "as of now" report has no date range


def test_dead_stock_threshold_and_cash_tied_up(
    client: TestClient, owner: dict[str, str], lines: dict[str, Any]
) -> None:
    r = report(client, owner, "dead-stock", days=60)
    assert [row["sku"] for row in r["rows"]] == [lines["a"]["sku"]]
    assert r["meta"]["tied_up"] == "2000.00"
    r = report(client, owner, "dead-stock", days=30)
    assert {row["sku"] for row in r["rows"]} == {lines["a"]["sku"], lines["c"]["sku"]}
    assert r["rows"][0]["value"] == "2000.00" and r["totals"]["value"] == "2800.00"  # biggest first
    assert report(client, owner, "dead-stock", days=365)["rows"] == []


def test_reorder_suggestions_from_sales_velocity(
    client: TestClient, owner: dict[str, str], make_product: Any
) -> None:
    p = make_product(name="Fast", price="1000.00", cost_price="400.00")
    fast, plenty = p["variants"]
    store = client.get("/stores", headers=owner).json()[0]["id"]
    for v, qty in ((fast, 5), (plenty, 500)):
        open_stock(client, owner, store, v["id"], qty)
    for v in (fast, plenty):  # 30 units each over the last 30 days
        insert_sale(client, owner, v, "Fast", days_ago(5), qty=30)
    q = make_product(name="Never sold", price="1000.00", cost_price="400.00")
    open_stock(client, owner, store, q["variants"][0]["id"], 1)

    r = report(client, owner, "reorder", days=30, cover=30)
    assert [row["sku"] for row in r["rows"]] == [
        fast["sku"]
    ]  # plenty has enough; never-sold has no demand
    row = r["rows"][0]
    assert (row["per_day"], row["on_hand"], row["days_left"], row["suggested"]) == (
        "1.00",
        5,
        "5",
        25,
    )
    assert row["cost"] == "10000.00" and r["totals"]["suggested"] == 25
    # A shorter cover needs less; a very short one needs nothing.
    assert report(client, owner, "reorder", days=30, cover=10)["rows"][0]["suggested"] == 5
    assert report(client, owner, "reorder", days=30, cover=5)["rows"] == []


def test_size_and_colour_mix_is_net_of_returns(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    sale = sell(client, owner, shop, qty=3, pay="3897.00")
    do_return(client, owner, return_body(sale, refund="1299.00"))
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()  # reports use Indian dates
    r = report(client, owner, "size-colour", **{"from": today, "to": today})
    # 3 sold, 1 returned: 2 net units and 2 x 1299 of revenue, all in one size and one colour.
    sizes = [x for x in r["rows"] if x["dimension"] == "Size"]
    colours = [x for x in r["rows"] if x["dimension"] == "Colour"]
    assert [(x["units"], x["revenue"], x["share"]) for x in sizes] == [(2, "2598.00", "100.0")]
    assert [(x["value"], x["units"]) for x in colours] == [("Blue", 2)]
    assert [x["dimension"] for x in r["rows"]] == ["Size", "Colour"]


def test_exports_validation_and_permissions(
    client: TestClient, owner: dict[str, str], lines: dict[str, Any], make_user: Any
) -> None:
    for name in ("stock-ageing", "dead-stock", "size-colour", "reorder"):
        csv = client.get(f"/reports/{name}.csv", headers=owner)
        pdf = client.get(f"/reports/{name}.pdf", headers=owner)
        assert csv.status_code == 200 and pdf.status_code == 200, name
        assert pdf.content.startswith(b"%PDF")
    assert "Alpha" in client.get("/reports/stock-ageing.csv", headers=owner).text
    assert client.get("/reports/dead-stock", headers=owner, params={"days": 3}).status_code == 422
    cashier = make_user("Cashier", "insight@example.com", [])
    assert client.get("/reports/stock-ageing", headers=cashier).status_code == 403
    _ = (D, stock)
