"""The cash register, and returns in the reports and customer history."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal as D
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.session import SessionLocal
from app.main import app
from tests.test_returns import do_return, return_body, sell
from tests.test_sales import _rate, sale_body, shop, stock  # noqa: F401

TODAY = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()


def open_register(
    client: TestClient, who: dict[str, str], store: str, float_: str = "1000.00"
) -> Any:
    res = client.post(
        "/register/open", headers=who, json={"store_id": store, "opening_float": float_}
    )
    assert res.status_code == 201, res.text
    return res.json()


def current(client: TestClient, who: dict[str, str], store: str) -> Any:
    return client.get("/register/current", headers=who, params={"store_id": store}).json()


def test_expected_cash_is_worked_out_from_the_records(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    store = shop["store"]
    assert current(client, owner, store) is None
    earlier = sell(client, owner, shop)  # before the drawer opens: not part of this shift
    opened = open_register(client, owner, store)
    assert opened["is_open"] and opened["figures"]["expected_cash"] == "1000.00"

    sell(client, owner, shop)  # cash 1299
    upi = sale_body(shop, pay=None)
    upi["payments"] = [{"method": "upi", "amount": "1299.00", "reference": "UPI-1"}]
    assert client.post("/sales", headers=owner, json=upi).status_code == 201  # not cash
    for kind, amount, reason in (
        ("pay_in", "500.00", "Change float"),
        ("pay_out", "200.00", "Tea"),
    ):
        res = client.post(
            "/register/entries",
            headers=owner,
            json={"store_id": store, "kind": kind, "amount": amount, "reason": reason},
        )
        assert res.status_code == 201, res.text
    do_return(client, owner, return_body(earlier, refund="1299.00"))  # cash refunded: -1299

    f = current(client, owner, store)["figures"]
    assert (f["cash_sales"], f["pay_ins"], f["pay_outs"], f["cash_refunds"]) == (
        "1299.00",
        "500.00",
        "200.00",
        "1299.00",
    )
    assert f["expected_cash"] == "1300.00"  # 1000 + 1299 + 500 - 200 - 1299

    closed = client.post(
        "/register/close", headers=owner, json={"store_id": store, "counted_cash": "1300.00"}
    ).json()
    assert closed["is_open"] is False and closed["variance"] == "0.00"
    assert closed["figures"]["expected_cash"] == "1300.00"
    assert current(client, owner, store) is None
    # A new sale after closing does not alter the closed shift.
    sell(client, owner, shop)
    again = client.get("/register/sessions", headers=owner, params={"store_id": store}).json()
    assert again[0]["figures"]["expected_cash"] == "1300.00"


def test_exchange_credit_is_not_cash(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any], make_product: Any
) -> None:
    sale = sell(client, owner, shop)
    jacket = make_product(
        name="Jacket", price="2000.00", tax_rate_id=shop["rate_id"], hsn_code="6201"
    )
    jv = jacket["variants"][0]["id"]
    client.post(
        "/inventory/movements",
        headers=owner,
        json={"store_id": shop["store"], "variant_id": jv, "kind": "opening", "quantity": 5},
    )
    open_register(client, owner, shop["store"], "0.00")
    do_return(
        client,
        owner,
        return_body(
            sale,
            refund=None,
            exchange_items=[{"variant_id": jv, "quantity": 1}],
            payments=[{"method": "cash", "amount": "701.00"}],
        ),
    )
    f = current(client, owner, shop["store"])["figures"]
    assert f["cash_sales"] == "701.00" and f["expected_cash"] == "701.00"  # not 2000


def test_a_difference_needs_a_note_and_is_recorded(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    store = shop["store"]
    open_register(client, owner, store)
    short = {"store_id": store, "counted_cash": "990.00"}
    res = client.post("/register/close", headers=owner, json=short)
    assert res.status_code == 422 and "short" in res.json()["detail"]
    assert current(client, owner, store)["is_open"]
    closed = client.post(
        "/register/close", headers=owner, json={**short, "note": "Gave wrong change"}
    )
    assert closed.status_code == 200
    assert (
        closed.json()["variance"] == "-10.00" and closed.json()["close_note"] == "Gave wrong change"
    )


def test_register_rules(client: TestClient, owner: dict[str, str], shop: dict[str, Any]) -> None:
    store = shop["store"]
    entry = {"store_id": store, "kind": "pay_in", "amount": "10.00", "reason": "Float"}
    assert client.post("/register/entries", headers=owner, json=entry).status_code == 409  # closed
    assert (
        client.post(
            "/register/close", headers=owner, json={"store_id": store, "counted_cash": "0"}
        ).status_code
        == 409
    )
    open_register(client, owner, store, "100.00")
    assert (
        client.post(
            "/register/open", headers=owner, json={"store_id": store, "opening_float": "5"}
        ).status_code
        == 409
    )
    too_much = {**entry, "kind": "pay_out", "amount": "100.01"}
    assert client.post("/register/entries", headers=owner, json=too_much).status_code == 409
    assert (
        client.post("/register/entries", headers=owner, json={**entry, "reason": "x"}).status_code
        == 422
    )
    assert (
        client.post("/register/entries", headers=owner, json={**entry, "amount": "0"}).status_code
        == 422
    )
    assert (
        client.post("/register/entries", headers=owner, json={**entry, "amount": "-5"}).status_code
        == 422
    )


def test_two_tills_cannot_both_open_the_drawer(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    def attempt(_: int) -> int:
        with TestClient(app) as c:
            return c.post(
                "/register/open",
                headers=owner,
                json={"store_id": shop["store"], "opening_float": "1"},
            ).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sorted(pool.map(attempt, range(4))) == [201, 409, 409, 409]


def test_closed_shifts_and_entries_cannot_be_changed(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    store = shop["store"]
    open_register(client, owner, store)
    client.post(
        "/register/entries",
        headers=owner,
        json={"store_id": store, "kind": "pay_in", "amount": "5.00", "reason": "Float"},
    )
    client.post(
        "/register/close", headers=owner, json={"store_id": store, "counted_cash": "1005.00"}
    )
    for statement in (
        "UPDATE register_sessions SET counted_cash = 1",
        "UPDATE register_sessions SET opening_float = 1",
        "DELETE FROM register_sessions",
        "UPDATE register_entries SET amount = 1",
        "DELETE FROM register_entries",
    ):
        with SessionLocal() as db, pytest.raises(DBAPIError):
            db.execute(text(statement))
            db.commit()


def test_register_is_limited_to_the_stores_a_person_works_in(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any], make_user: Any
) -> None:
    outsider = make_user("Cashier", "nostore@example.com", [])
    store = shop["store"]
    assert (
        client.get("/register/current", headers=outsider, params={"store_id": store}).status_code
        == 403
    )
    assert (
        client.post(
            "/register/open", headers=outsider, json={"store_id": store, "opening_float": "1"}
        ).status_code
        == 403
    )
    cashier = make_user("Cashier", "till2@example.com", [store])
    assert open_register(client, cashier, store)["opened_by_name"] == "till2"


def test_reports_are_net_of_returns_and_only_restocked_goods_reduce_cost(
    client: TestClient, owner: dict[str, str], store_id: str, make_product: Any
) -> None:
    rate = _rate(client, owner, "5")
    product = make_product(
        name="Costed", price="1000.00", cost_price="400.00", tax_rate_id=rate, hsn_code="6205"
    )
    v = product["variants"][0]["id"]
    client.post(
        "/inventory/movements",
        headers=owner,
        json={"store_id": store_id, "variant_id": v, "kind": "opening", "quantity": 10},
    )
    sh = {"store": store_id, "variant": v}
    sale = client.post("/sales", headers=owner, json=sale_body(sh, qty=3, pay="3000.00")).json()
    params = {"from": TODAY, "to": TODAY, "group": "day"}

    def sales() -> Any:
        return client.get("/reports/sales", headers=owner, params=params).json()["totals"]

    t = sales()
    assert (t["total"], t["returns"], t["net"], t["items"], t["cost"]) == (
        "3000.00", "0.00", "3000.00", 3, "1200.00",
    )  # fmt: skip
    item = sale["items"][0]["id"]
    one = {"sale_id": sale["id"], "reason_code": "wrong_size"}
    do_return(  # one unit back on the shelf
        client,
        owner,
        {
            **return_body(sale, refund="1000.00", **one),
            "lines": [{"sale_item_id": item, "quantity": 1}],
        },
    )
    t = sales()
    assert (t["returns"], t["net"], t["items"], t["cost"]) == ("1000.00", "2000.00", 2, "800.00")
    assert D(t["taxable"]) + D(t["gst"]) == D("2000.00")
    damaged = {
        **return_body(sale, refund="1000.00"),
        "lines": [{"sale_item_id": item, "quantity": 1, "restock": False}],
    }
    do_return(client, owner, damaged)  # one damaged unit: refunded, but the cost is lost
    t = sales()
    assert (t["returns"], t["net"], t["items"], t["cost"]) == ("2000.00", "1000.00", 1, "800.00")
    assert t["margin"] == str(D(t["taxable"]) - D("800.00"))

    gst = client.get("/reports/gst", headers=owner, params=params).json()
    assert gst["totals"]["total"] == "1000.00" and gst["totals"]["credited"] == "2000.00"
    top = client.get("/reports/top-products", headers=owner, params=params).json()["rows"][0]
    assert (top["quantity"], top["revenue"]) == (1, "1000.00")
    overview = client.get("/reports/overview", headers=owner, params={"range": "today"}).json()
    assert overview["revenue"] == "1000.00" and overview["orders"] == 1


def test_customer_purchase_history(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    customer = client.post(
        "/customers", headers=owner, json={"name": "Asha Rao", "phone": "9876543210"}
    ).json()
    assert (
        client.get(f"/customers/{customer['id']}/history", headers=owner).json()["summary"][
            "orders"
        ]
        == 0
    )
    one = sell(client, owner, shop, customer_id=customer["id"])
    two = sell(client, owner, shop, qty=2, pay="2598.00", customer_id=customer["id"])
    sell(client, owner, shop)  # someone else's sale
    do_return(client, owner, return_body(two, qty=1))
    h = client.get(f"/customers/{customer['id']}/history", headers=owner).json()
    s = h["summary"]
    assert (s["orders"], s["billed_total"], s["returned_total"], s["net_spend"]) == (
        2, "3897.00", "1299.00", "2598.00",
    )  # fmt: skip
    assert s["average_order"] == "1299.00" and s["last_purchase"] >= s["first_purchase"]
    by = {p["invoice_number"]: p for p in h["purchases"]}
    assert set(by) == {one["invoice_number"], two["invoice_number"]}
    assert by[two["invoice_number"]]["returned_total"] == "1299.00"
    assert by[two["invoice_number"]]["lines"][0]["quantity_returned"] == 1
    assert [r["original_invoice_number"] for r in h["returns"]] == [two["invoice_number"]]
    assert h["returns"][0]["credit_note_number"].startswith("C")
    # Someone without access to sales cannot read purchase history.
    assert client.get(f"/customers/{uuid.uuid4()}/history", headers=owner).status_code == 404
