"""Loyalty points and customer segments."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.main import app
from app.models import Sale
from tests.conftest import login
from tests.test_returns import do_return, return_body, sell
from tests.test_sales import sale_body, shop, stock  # noqa: F401


def customer(client: TestClient, owner: dict[str, str], name: str, consent: bool = False) -> str:
    phone = f"9{uuid.uuid4().int % 10**9:09d}"
    body = {"name": name, "phone": phone, "marketing_consent": consent}
    res = client.post("/customers", headers=owner, json=body)
    assert res.status_code == 201, res.text
    return str(res.json()["id"])


def points(client: TestClient, owner: dict[str, str], cid: str) -> dict[str, Any]:
    res = client.get(f"/customers/{cid}/loyalty", headers=owner)
    assert res.status_code == 200, res.text
    return dict(res.json())


def test_points_are_earned_on_net_spend(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    cid = customer(client, owner, "Asha")
    sell(client, owner, shop, customer_id=cid)  # 1299 -> floor(12.99) = 12 points
    p = points(client, owner, cid)
    assert p["balance"] == 12 and p["balance_value"] == "12.00"
    assert (p["points_per_100"], p["rupees_per_point"]) == (1, "1.00")
    assert [(e["kind"], e["points"], e["balance_after"]) for e in p["entries"]] == [
        ("earn", 12, 12)
    ]
    sell(client, owner, shop)  # a walk-in earns nothing and breaks nothing
    assert points(client, owner, cid)["balance"] == 12


def test_redeeming_points_pays_part_of_a_sale(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    cid = customer(client, owner, "Bina")
    sell(client, owner, shop, customer_id=cid)  # 12 points
    body = sale_body(shop, pay="1294.00", customer_id=cid, redeem_points=5)
    res = client.post("/sales", headers=owner, json=body)
    assert res.status_code == 201, res.text
    pays = sorted((p["method"], p["amount"], p["reference"]) for p in res.json()["payments"])
    assert pays == [("cash", "1294.00", None), ("points", "5.00", "5 points")]
    # Spent 5, then earned 12 on the 1294 actually paid: 12 - 5 + 12.
    assert points(client, owner, cid)["balance"] == 19
    assert client.get(f"/sales/{res.json()['id']}/invoice.pdf", headers=owner).status_code == 200
    # Retrying the same request does not spend or earn twice.
    assert client.post("/sales", headers=owner, json=body).status_code == 200
    assert points(client, owner, cid)["balance"] == 19


def test_redemption_rules(client: TestClient, owner: dict[str, str], shop: dict[str, Any]) -> None:
    cid = customer(client, owner, "Chitra")
    sell(client, owner, shop, customer_id=cid)  # 12 points

    def attempt(**kw: Any) -> Any:
        return client.post("/sales", headers=owner, json=sale_body(shop, customer_id=cid, **kw))

    assert attempt(pay="1299.00", redeem_points=5).status_code == 422  # payments + points != total
    assert attempt(pay="1280.00", redeem_points=13).status_code == 409  # more than she has
    no_customer = client.post(
        "/sales", headers=owner, json=sale_body(shop, pay="1290.00", redeem_points=9)
    )
    assert no_customer.status_code == 422 and "customer" in no_customer.json()["detail"]
    assert points(client, owner, cid)["balance"] == 12  # nothing was spent by the refusals
    assert stock(client, owner, shop) == 9  # nor was any stock taken

    manager_gift = client.post(
        f"/customers/{cid}/loyalty/adjust",
        headers=owner,
        json={"points": 2000, "reason": "Welcome gift"},
    )
    assert manager_gift.status_code == 200
    assert attempt(pay=None, redeem_points=1400).status_code == 422  # worth more than the sale
    whole = attempt(pay=None, redeem_points=1299)  # points pay for all of it
    assert whole.status_code == 201, whole.text
    assert [p["method"] for p in whole.json()["payments"]] == ["points"]
    assert points(client, owner, cid)["balance"] == 12 + 2000 - 1299  # a free sale earns nothing


def test_two_tills_cannot_spend_the_same_points(
    client: TestClient,
    owner: dict[str, str],
    shop: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cid = customer(client, owner, "Divya")
    sell(client, owner, shop, customer_id=cid)  # 12 points
    # Stop earning, so a successful sale does not refill the points the next till wants to spend.
    monkeypatch.setattr(get_settings(), "loyalty_points_per_100", 0)

    def attempt(_: int) -> int:
        with TestClient(app) as c:
            body = sale_body(shop, pay="1287.00", customer_id=cid, redeem_points=12)
            return c.post("/sales", headers=owner, json=body).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = sorted(pool.map(attempt, range(4)))
    assert codes == [201, 409, 409, 409]
    assert points(client, owner, cid)["balance"] == 0  # spent once, by one till only


def test_returns_take_back_the_points_the_goods_earned(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    cid = customer(client, owner, "Esha")
    sale = sell(client, owner, shop, qty=2, pay="2598.00", customer_id=cid)  # 25 points
    assert points(client, owner, cid)["balance"] == 25
    do_return(client, owner, return_body(sale, refund="1299.00"))  # half back: ceil(12.5) = 13
    assert points(client, owner, cid)["balance"] == 12
    do_return(
        client, owner, return_body(sale, refund="1299.00")
    )  # the rest: never more than earned
    p = points(client, owner, cid)
    assert p["balance"] == 0
    assert [e["kind"] for e in p["entries"]].count("reverse") == 2
    assert sum(e["points"] for e in p["entries"] if e["kind"] == "reverse") == -25
    log = client.get("/audit-logs", headers=owner, params={"action_prefix": "return."}).json()
    assert log[0]["after"]["points_taken_back"] == 12


def test_points_already_spent_cannot_go_below_zero_on_a_return(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    cid = customer(client, owner, "Farah")
    sale = sell(client, owner, shop, qty=2, pay="2598.00", customer_id=cid)  # 25 points
    client.post(
        f"/customers/{cid}/loyalty/adjust",
        headers=owner,
        json={"points": -22, "reason": "Spent in store"},
    )
    assert points(client, owner, cid)["balance"] == 3
    do_return(client, owner, return_body(sale, qty=2, refund="2598.00"))  # owes 25, has 3
    assert points(client, owner, cid)["balance"] == 0


def test_manual_adjustments(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any], make_user: Any
) -> None:
    cid = customer(client, owner, "Gita")
    adj = f"/customers/{cid}/loyalty/adjust"
    ok = client.post(adj, headers=owner, json={"points": 50, "reason": "Birthday"})
    assert ok.status_code == 200 and ok.json()["balance"] == 50
    assert ok.json()["entries"][0]["by"] and ok.json()["entries"][0]["note"] == "Birthday"
    assert (
        client.post(adj, headers=owner, json={"points": -51, "reason": "Too much"}).status_code
        == 409
    )
    assert (
        client.post(adj, headers=owner, json={"points": 0, "reason": "Nothing"}).status_code == 422
    )
    assert client.post(adj, headers=owner, json={"points": 5, "reason": "x"}).status_code == 422
    cashier = make_user("Cashier", "lp@example.com", [shop["store"]])
    assert (
        client.post(adj, headers=cashier, json={"points": 5, "reason": "Sneaky"}).status_code == 403
    )
    assert client.get(f"/customers/{cid}/loyalty", headers=cashier).status_code == 200  # can see
    assert client.get(f"/customers/{uuid.uuid4()}/loyalty", headers=owner).status_code == 404
    log = client.get("/audit-logs", headers=owner, params={"action_prefix": "loyalty."}).json()
    assert log[0]["action"] == "loyalty.adjusted"


def test_the_ledger_cannot_be_edited(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any]
) -> None:
    cid = customer(client, owner, "Hema")
    sell(client, owner, shop, customer_id=cid)
    for statement in ("UPDATE loyalty_ledger SET points = 999", "DELETE FROM loyalty_ledger"):
        with SessionLocal() as db, pytest.raises(DBAPIError):
            db.execute(text(statement))
            db.commit()


def old_sale(client: TestClient, owner: dict[str, str], cid: str, days: int, total: str) -> None:
    me = client.get("/auth/me", headers=owner).json()
    store = client.get("/stores", headers=owner).json()[0]["id"]
    with SessionLocal() as db:
        db.add(
            Sale(
                business_id=uuid.UUID(me["business_id"]), store_id=uuid.UUID(store),
                customer_id=uuid.UUID(cid), user_id=uuid.UUID(me["id"]),
                idempotency_key=uuid.uuid4(),
                sold_at=datetime.now(UTC) - timedelta(days=days), place_of_supply="27",
                is_interstate=False, discount_total=D(0), taxable_total=D(total), cgst_total=D(0),
                sgst_total=D(0), igst_total=D(0), round_off=D(0), grand_total=D(total),
            )
        )  # fmt: skip
        db.commit()


def test_segments(
    client: TestClient, owner: dict[str, str], shop: dict[str, Any], roles: dict[str, str]
) -> None:
    customer(client, owner, "Never Bought", consent=True)  # no purchases: a prospect
    new = customer(client, owner, "New One", consent=True)
    repeat = customer(client, owner, "Repeat One")
    lapsed = customer(client, owner, "Lapsed One", consent=True)
    big = customer(client, owner, "Big Spender")
    returned = customer(client, owner, "Returner")
    old_sale(client, owner, new, 5, "800.00")
    old_sale(client, owner, repeat, 10, "500.00")
    old_sale(client, owner, repeat, 40, "500.00")
    old_sale(client, owner, lapsed, 100, "700.00")
    old_sale(client, owner, big, 20, "12000.00")
    # Spent over the line, but then returned goods bring the net below it.
    old_sale(client, owner, returned, 15, "10000.00")
    sale = sell(client, owner, shop, qty=2, pay="2598.00", customer_id=returned)
    do_return(
        client, owner, return_body(sale, qty=2, refund="2598.00")
    )  # net 10000: still high value
    sale2 = sell(client, owner, shop, qty=1, customer_id=returned)
    do_return(client, owner, return_body(sale2, refund="1299.00"))

    by = {s["id"]: s for s in client.get("/segments", headers=owner).json()}
    assert {k: v["customers"] for k, v in by.items()} == {
        "high_value": 2, "repeat": 1, "new": 1, "lapsed": 1, "prospect": 1,
    }  # fmt: skip
    assert by["lapsed"]["with_consent"] == 1 and by["prospect"]["with_consent"] == 1
    assert by["high_value"]["net_spend"] == "22000.00"  # 12000 + 10000, returns netted out
    assert by["lapsed"]["description"].startswith("Last bought more than 90 days ago")
    members = client.get("/segments/high_value/members", headers=owner).json()
    assert [m["name"] for m in members] == ["Big Spender", "Returner"]  # biggest spender first
    assert members[0]["orders"] == 1 and members[0]["net_spend"] == "12000.00"
    assert client.get("/segments/nonsense/members", headers=owner).status_code == 404

    # Seeing who spends what needs access to sales.
    made = client.post(
        "/roles", headers=owner, json={"name": "Contacts", "permissions": ["customer:read"]}
    )
    user = {
        "email": "contacts@example.com", "full_name": "Contacts", "password": "user-password-1",
        "role_id": made.json()["id"], "store_ids": [],
    }  # fmt: skip
    client.post("/users", headers=owner, json=user)
    limited = login(client, "contacts@example.com", "user-password-1")
    assert client.get("/segments", headers=limited).status_code == 403
