"""Returns, refunds, exchanges and credit notes."""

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

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.main import app
from app.services.gst import financial_year
from tests.test_sales import _rate, sale_body, shop, stock  # noqa: F401

FY = financial_year(datetime.now(ZoneInfo("Asia/Kolkata")).date())
CN_PREFIX = f"CMAIN/{FY[2:4]}{FY[5:7]}/"


def sell(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any], qty: int = 1, **kw: Any
) -> dict[str, Any]:
    pay = kw.pop("pay", str(D("1299.00") * qty))
    res = client.post("/sales", headers=owner, json=sale_body(shop, qty=qty, pay=pay, **kw))
    assert res.status_code == 201, res.text
    return dict(res.json())


def return_body(
    sale: dict[str, Any], qty: int = 1, refund: str | None = "1299.00", **extra: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "idempotency_key": str(uuid.uuid4()),
        "sale_id": sale["id"],
        "reason_code": "wrong_size",
        "lines": [{"sale_item_id": sale["items"][0]["id"], "quantity": qty, "restock": True}],
        "refunds": [{"method": "cash", "amount": refund}] if refund else [],
        **extra,
    }
    return body


def do_return(client: TestClient, who: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
    res = client.post("/returns", headers=who, json=body)
    assert res.status_code == 201, res.text
    return dict(res.json())


def test_full_return_refunds_price_paid_issues_credit_note_and_restocks(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    sale = sell(client, owner, shop)
    assert stock(client, owner, shop) == 9
    ret = do_return(client, owner, return_body(sale))
    assert ret["credit_note_number"] == CN_PREFIX + "00001"
    assert len(ret["credit_note_number"]) <= 16
    assert ret["original_invoice_number"] == sale["invoice_number"]
    assert ret["total"] == "1299.00"
    assert ret["lines"][0]["line_total"] == "1299.00"
    # 1299 at 5% inclusive: 1237.14 taxable + 61.86 tax (30.93 + 30.93)
    assert (ret["taxable_total"], ret["cgst_total"], ret["sgst_total"]) == (
        "1237.14",
        "30.93",
        "30.93",
    )
    assert stock(client, owner, shop) == 10
    # The original invoice is untouched and still the only thing at that number.
    again = client.get(f"/sales/{sale['id']}", headers=owner).json()
    assert again["grand_total"] == "1299.00" and again["invoice_number"] == sale["invoice_number"]
    assert client.get(f"/sales/{sale['id']}/invoice.pdf", headers=owner).status_code == 200
    listed = client.get("/sales", headers=owner, params={"store_id": shop["store"]}).json()
    assert [s["invoice_number"] for s in listed].count(sale["invoice_number"]) == 1


def test_refund_is_the_price_paid_not_the_price_today_and_respects_discount(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    body = sale_body(shop, pay="1199.00")
    body["items"][0]["discount"] = "100.00"
    sale = client.post("/sales", headers=owner, json=body).json()
    # The shelf price goes up afterwards.
    res = client.patch(
        f"/products/{shop['product']['id']}", headers=owner, json={"selling_price": "1999.00"}
    )
    assert res.status_code == 200, res.text
    ret = do_return(client, owner, return_body(sale, refund="1199.00"))
    assert ret["total"] == "1199.00"
    assert ret["lines"][0]["line_total"] == "1199.00"


def test_partial_returns_add_up_exactly_and_never_exceed_the_sale(
    client: TestClient, owner: dict[str, str], store_id: str, make_product: Any
) -> None:
    rate = _rate(client, owner, "12")
    product = make_product(name="Odd price", price="333.33", tax_rate_id=rate, hsn_code="6205")
    v = product["variants"][0]["id"]
    client.post(
        "/inventory/movements",
        headers=owner,
        json={"store_id": store_id, "variant_id": v, "kind": "opening", "quantity": 10},
    )
    shop3 = {"store": store_id, "variant": v}
    sale = client.post("/sales", headers=owner, json=sale_body(shop3, qty=3, pay="1000.00")).json()
    item = sale["items"][0]
    assert item["line_total"] == "999.99" and sale["grand_total"] == "1000.00"
    totals, taxable, cgst, sgst, lines = D(0), D(0), D(0), D(0), D(0)
    for _ in range(3):
        preview = client.post(
            "/returns/preview",
            headers=owner,
            json={"sale_id": sale["id"], "lines": [{"sale_item_id": item["id"], "quantity": 1}]},
        ).json()
        r = do_return(
            client,
            owner,
            return_body(sale, refund=preview["credit_total"]),
        )
        assert r["total"] == preview["credit_total"]
        totals += D(r["total"])
        taxable += D(r["taxable_total"])
        cgst += D(r["cgst_total"])
        sgst += D(r["sgst_total"])
        lines += D(r["lines"][0]["line_total"])
    # Line components add up to the invoice line exactly; the credit never exceeds the sale.
    assert (taxable, cgst, sgst) == (D(item["taxable_value"]), D(item["cgst"]), D(item["sgst"]))
    assert lines == D(item["line_total"])
    assert totals <= D(sale["grand_total"])
    assert (
        client.get(f"/returns/sale/{sale['id']}", headers=owner).json()["lines"][0][
            "quantity_returnable"
        ]
        == 0
    )


def test_cannot_return_more_than_sold_or_return_twice(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    sale = sell(client, owner, shop, qty=2, pay="2598.00")
    over = client.post("/returns", headers=owner, json=return_body(sale, qty=3, refund="3897.00"))
    assert over.status_code == 409 and "Only 2" in over.json()["detail"]
    do_return(client, owner, return_body(sale, qty=2, refund="2598.00"))
    again = client.post("/returns", headers=owner, json=return_body(sale, qty=1))
    assert again.status_code == 409 and "already been returned in full" in again.json()["detail"]
    assert stock(client, owner, shop) == 10  # restocked once, not twice


def test_refunds_must_match_the_credit_and_electronic_ones_need_a_reference(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    sale = sell(client, owner, shop)
    for refund in ("1000.00", "1500.00"):
        res = client.post("/returns", headers=owner, json=return_body(sale, refund=refund))
        assert res.status_code == 422 and "must match" in res.json()["detail"]
    res = client.post(
        "/returns",
        headers=owner,
        json=return_body(sale, refund=None, refunds=[{"method": "upi", "amount": "1299.00"}]),
    )
    assert res.status_code == 422  # a UPI refund needs a reference
    split = return_body(
        sale,
        refund=None,
        refunds=[
            {"method": "cash", "amount": "299.00"},
            {"method": "upi", "amount": "1000.00", "reference": "UPI-REF-1"},
        ],
    )
    ret = do_return(client, owner, split)
    assert sorted((r["method"], r["amount"]) for r in ret["refunds"]) == [
        ("cash", "299.00"),
        ("upi", "1000.00"),
    ]
    assert stock(client, owner, shop) == 10  # failed attempts changed nothing


def test_damaged_goods_are_not_put_back_on_the_shelf(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    sale = sell(client, owner, shop)
    body = return_body(sale, reason_code="defective")
    body["lines"][0]["restock"] = False
    ret = do_return(client, owner, body)
    assert ret["lines"][0]["restocked"] is False
    assert stock(client, owner, shop) == 9
    kinds = [
        m["movement_type"]
        for m in client.get(
            "/inventory/movements", headers=owner, params={"store_id": shop["store"]}
        ).json()
    ]
    assert "return" not in kinds


def test_retrying_a_return_does_not_record_it_twice(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    sale = sell(client, owner, shop)
    body = return_body(sale)
    first = client.post("/returns", headers=owner, json=body)
    second = client.post("/returns", headers=owner, json=body)
    assert (first.status_code, second.status_code) == (201, 200)
    assert second.json()["replayed"] is True
    assert second.json()["credit_note_number"] == first.json()["credit_note_number"]
    assert stock(client, owner, shop) == 10
    other = {**body, "sale_id": str(uuid.uuid4())}
    assert client.post("/returns", headers=owner, json=other).status_code in (404, 409)


def test_two_tills_cannot_return_the_same_item_at_once(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    sale = sell(client, owner, shop)

    def attempt(_: int) -> int:
        with TestClient(app) as c:
            return c.post("/returns", headers=owner, json=return_body(sale)).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = sorted(pool.map(attempt, range(4)))
    assert codes == [201, 409, 409, 409]
    assert stock(client, owner, shop) == 10


def test_returns_after_the_window_need_a_managers_permission(
    client: TestClient,
    owner: dict[str, str],
    shop: dict[str, Any],
    make_user: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cashier = make_user("Cashier", "till@example.com", [shop["store"]])
    sale = sell(client, cashier, shop)
    monkeypatch.setattr(get_settings(), "return_window_days", -1)  # everything is "too old"
    preview = client.post(
        "/returns/preview",
        headers=cashier,
        json={
            "sale_id": sale["id"],
            "lines": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}],
        },
    ).json()
    assert preview["needs_override"] is True
    res = client.post("/returns", headers=cashier, json=return_body(sale))
    assert res.status_code == 403 and "manager" in res.json()["detail"]
    assert stock(client, owner, shop) == 9
    ret = do_return(client, owner, return_body(sale))  # the owner may override
    assert ret["total"] == "1299.00"


def test_a_cashier_cannot_return_against_a_store_they_do_not_work_in(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any], make_user: Any
) -> None:
    sale = sell(client, owner, shop)
    outsider = make_user("Cashier", "outsider@example.com", [])
    assert client.post("/returns", headers=outsider, json=return_body(sale)).status_code == 403
    assert (
        client.get(
            "/returns/find", headers=outsider, params={"store_id": shop["store"], "q": "MAIN"}
        ).status_code
        == 403
    )


def test_exchange_for_a_dearer_item_collects_the_difference(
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
    body = return_body(
        sale,
        refund=None,
        exchange_items=[{"variant_id": jv, "quantity": 1}],
        payments=[{"method": "cash", "amount": "701.00"}],
    )
    # Paying the wrong difference is refused and leaves no trace.
    bad = {
        **body,
        "idempotency_key": str(uuid.uuid4()),
        "payments": [{"method": "cash", "amount": "700.00"}],
    }
    assert client.post("/returns", headers=owner, json=bad).status_code == 422
    assert stock(client, owner, shop) == 9
    ret = do_return(client, owner, body)
    assert ret["return_type"] == "exchange" and ret["total"] == "1299.00"
    assert ret["refunds"] == [] and ret["exchange_total"] == "2000.00"
    invoice = client.get(f"/sales/{ret['exchange_sale_id']}", headers=owner).json()
    assert invoice["invoice_number"] == ret["exchange_invoice_number"]
    assert sorted((p["method"], p["amount"]) for p in invoice["payments"]) == [
        ("cash", "701.00"),
        ("credit_note", "1299.00"),
    ]
    credit = next(p for p in invoice["payments"] if p["method"] == "credit_note")
    assert credit["reference"] == ret["credit_note_number"]
    assert stock(client, owner, shop) == 10  # shirt back
    assert stock(client, owner, shop, jv) == 4  # jacket out


def test_exchange_for_a_cheaper_item_refunds_the_difference(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any], make_product: Any
) -> None:
    sale = sell(client, owner, shop)
    tee = make_product(name="Tee", price="500.00", tax_rate_id=shop["rate_id"], hsn_code="6109")
    tv = tee["variants"][0]["id"]
    client.post(
        "/inventory/movements",
        headers=owner,
        json={"store_id": shop["store"], "variant_id": tv, "kind": "opening", "quantity": 5},
    )
    body = return_body(sale, refund="799.00", exchange_items=[{"variant_id": tv, "quantity": 1}])
    ret = do_return(client, owner, body)
    assert ret["refunds"][0]["amount"] == "799.00" and ret["exchange_total"] == "500.00"
    invoice = client.get(f"/sales/{ret['exchange_sale_id']}", headers=owner).json()
    assert [(p["method"], p["amount"]) for p in invoice["payments"]] == [("credit_note", "500.00")]


def test_exchange_can_sell_the_very_unit_that_came_back(
    client: TestClient, owner: dict[str, str], store_id: str, make_product: Any
) -> None:
    rate = _rate(client, owner, "5")
    product = make_product(name="Last one", price="1000.00", tax_rate_id=rate, hsn_code="6205")
    a, b = product["variants"][0]["id"], product["variants"][1]["id"]
    for v, q in ((a, 1), (b, 1)):
        client.post(
            "/inventory/movements",
            headers=owner,
            json={"store_id": store_id, "variant_id": v, "kind": "opening", "quantity": q},
        )
    shop1 = {"store": store_id, "variant": a}
    sale = client.post("/sales", headers=owner, json=sale_body(shop1, pay="1000.00")).json()
    assert stock(client, owner, shop1) == 0
    ret = do_return(
        client,
        owner,
        return_body(sale, refund=None, exchange_items=[{"variant_id": a, "quantity": 1}]),
    )
    assert ret["refunds"] == [] and ret["exchange_total"] == "1000.00"
    assert stock(client, owner, shop1) == 0


def test_find_and_returnable_quantities_and_credit_note_pdf(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    sale = sell(client, owner, shop, qty=2, pay="2598.00")
    found = client.get(
        "/returns/find",
        headers=owner,
        params={"store_id": shop["store"], "q": sale["invoice_number"][-8:]},
    ).json()
    assert [f["invoice_number"] for f in found] == [sale["invoice_number"]]
    assert found[0]["lines"][0]["quantity_returnable"] == 2
    assert found[0]["lines"][0]["unit_paid"] == "1299.00"
    ret = do_return(client, owner, return_body(sale, qty=1))
    after = client.get(f"/returns/sale/{sale['id']}", headers=owner).json()
    assert after["lines"][0]["quantity_returned"] == 1 and after["already_credited"] == "1299.00"
    pdf = client.get(f"/returns/{ret['id']}/credit-note.pdf", headers=owner)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    listing = client.get("/returns", headers=owner, params={"store_id": shop["store"]}).json()
    assert [r["credit_note_number"] for r in listing] == [ret["credit_note_number"]]
    assert client.get(f"/returns/{ret['id']}", headers=owner).json()["id"] == ret["id"]


def test_credit_note_numbers_are_a_separate_gap_free_series(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    numbers = []
    for _ in range(3):
        sale = sell(client, owner, shop)
        numbers.append(do_return(client, owner, return_body(sale))["credit_note_number"])
    assert numbers == [f"{CN_PREFIX}{n:05d}" for n in (1, 2, 3)]
    # A refused return does not burn a number.
    sale = sell(client, owner, shop)
    client.post("/returns", headers=owner, json=return_body(sale, refund="1.00"))
    assert do_return(client, owner, return_body(sale))["credit_note_number"] == f"{CN_PREFIX}00004"


def test_returns_are_append_only_and_audited(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    sale = sell(client, owner, shop)
    ret = do_return(client, owner, return_body(sale))
    for statement in (
        "UPDATE sale_returns SET total = 0",
        "DELETE FROM return_items",
        "UPDATE refunds SET amount = 1",
    ):
        with SessionLocal() as db, pytest.raises(DBAPIError):
            db.execute(text(statement))
            db.commit()
    log = client.get("/audit-logs", headers=owner, params={"action_prefix": "return."}).json()
    assert log[0]["action"] == "return.created"
    assert log[0]["after"]["credit_note"] == ret["credit_note_number"]
