"""Expenses and the profit and loss report, plus keeping system roles up to date."""

import uuid
from datetime import datetime
from decimal import Decimal as D
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError

from app.db.session import SessionLocal
from app.models import Permission, Role, RolePermission
from app.services.rbac import grant_missing_defaults
from tests.test_reports import insert_sale, ist

TODAY = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()


def spend(
    client: TestClient, who: dict[str, str], store: str, amount: str = "500.00", **kw: Any
) -> Any:
    body = {
        "store_id": store, "expense_date": "2026-11-02", "category": "rent", "amount": amount,
        "description": "November rent", **kw,
    }  # fmt: skip
    res = client.post("/expenses", headers=who, json=body)
    assert res.status_code == 201, res.text
    return res.json()


def test_record_list_and_void(client: TestClient, owner: dict[str, str], store_id: str) -> None:
    e = spend(client, owner, store_id)
    assert e["category_label"] == "Rent" and e["amount"] == "500.00" and e["created_by_name"]
    spend(client, owner, store_id, "120.50", category="utilities", expense_date="2026-11-03")
    listed = client.get("/expenses", headers=owner).json()
    assert [x["amount"] for x in listed] == ["120.50", "500.00"]  # newest date first
    only_rent = client.get("/expenses", headers=owner, params={"category": "rent"}).json()
    assert [x["id"] for x in only_rent] == [e["id"]]
    window = client.get("/expenses", headers=owner, params={"from": "2026-11-03"}).json()
    assert [x["amount"] for x in window] == ["120.50"]

    res = client.post(f"/expenses/{e['id']}/void", headers=owner, json={"reason": "Entered twice"})
    assert res.status_code == 200 and res.json()["is_voided"] and res.json()["voided_by_name"]
    assert [x["amount"] for x in client.get("/expenses", headers=owner).json()] == ["120.50"]
    everything = client.get("/expenses", headers=owner, params={"include_voided": True}).json()
    assert len(everything) == 2 and any(x["void_reason"] == "Entered twice" for x in everything)
    again = client.post(f"/expenses/{e['id']}/void", headers=owner, json={"reason": "Again please"})
    assert again.status_code == 409
    assert (
        client.post(
            f"/expenses/{uuid.uuid4()}/void", headers=owner, json={"reason": "Nope!"}
        ).status_code
        == 404
    )
    log = client.get("/audit-logs", headers=owner, params={"action_prefix": "expense."}).json()
    assert {x["action"] for x in log} == {"expense.created", "expense.voided"}


def test_validation(client: TestClient, owner: dict[str, str], store_id: str) -> None:
    base = {
        "store_id": store_id,
        "expense_date": "2026-11-02",
        "category": "rent",
        "amount": "10.00",
    }
    cases = [
        ({"amount": "0"}, 422), ({"amount": "-5"}, 422), ({"category": "yacht"}, 422),
        ({"expense_date": "2999-01-01"}, 422), ({"store_id": str(uuid.uuid4())}, 403),
    ]  # fmt: skip
    for patch, code in cases:
        assert (
            client.post("/expenses", headers=owner, json={**base, **patch}).status_code == code
        ), patch
    assert (
        client.post(
            f"/expenses/{uuid.uuid4()}/void", headers=owner, json={"reason": "x"}
        ).status_code
        == 422
    )
    cats = client.get("/expenses/categories", headers=owner).json()
    assert {"id": "rent", "label": "Rent"} in cats


def test_expenses_cannot_be_edited_or_deleted_even_with_sql(
    client: TestClient, owner: dict[str, str], store_id: str
) -> None:
    e = spend(client, owner, store_id)
    for statement in (
        f"UPDATE expenses SET amount = 1 WHERE id = '{e['id']}'",
        f"UPDATE expenses SET category = 'other' WHERE id = '{e['id']}'",
        "DELETE FROM expenses",
    ):
        with SessionLocal() as db, pytest.raises(DBAPIError):
            db.execute(text(statement))
            db.commit()
    client.post(f"/expenses/{e['id']}/void", headers=owner, json={"reason": "Wrong shop"})
    with SessionLocal() as db, pytest.raises(DBAPIError):  # a voided expense is final
        db.execute(text(f"UPDATE expenses SET void_reason = 'changed' WHERE id = '{e['id']}'"))
        db.commit()


def test_expense_permissions_are_not_given_to_managers_or_cashiers_by_default(
    client: TestClient, owner: dict[str, str], store_id: str, make_user: Any, roles: dict[str, str]
) -> None:
    for role in ("Manager", "Cashier"):
        who = make_user(role, f"{role.lower()}@example.com", [store_id])
        assert client.get("/expenses", headers=who).status_code == 403
        assert client.post("/expenses", headers=who, json={}).status_code == 403
    # An Owner can grant them deliberately through a custom role.
    made = client.post(
        "/roles", headers=owner,
        json={"name": "Accounts", "permissions": ["expense:read", "report:read"]},
    )  # fmt: skip
    assert made.status_code == 201, made.text
    res = client.post(
        "/users", headers=owner,
        json={"email": "books@example.com", "full_name": "Books", "password": "user-password-1",
              "role_id": made.json()["id"], "store_ids": [store_id]},
    )  # fmt: skip
    assert res.status_code == 201
    from tests.conftest import login

    books = login(client, "books@example.com", "user-password-1")
    assert client.get("/expenses", headers=books).status_code == 200  # can read
    assert (
        client.post("/expenses", headers=books, json={"store_id": store_id}).status_code == 403
    )  # not write


def test_profit_and_loss(
    client: TestClient, owner: dict[str, str], store_id: str, make_product: Any, make_user: Any
) -> None:
    variant = make_product("Alpha Shirt", price="1000.00")["variants"][0]
    insert_sale(client, owner, variant, "Alpha Shirt", ist(2026, 11, 2), qty=2)  # cost 400 each
    spend(client, owner, store_id, "500.00")
    spend(client, owner, store_id, "250.00", category="utilities", expense_date="2026-11-03")
    gone = spend(client, owner, store_id, "9999.00", category="marketing")
    client.post(f"/expenses/{gone['id']}/void", headers=owner, json={"reason": "Entered wrongly"})
    insert_sale(client, owner, variant, "Alpha Shirt", ist(2026, 11, 3), qty=1)

    r = client.get(
        "/reports/profit-loss", headers=owner,
        params={"from": "2026-11-01", "to": "2026-11-03", "group": "day"},
    ).json()  # fmt: skip
    by = {row["period"]: row for row in r["rows"]}
    # 2 x 1000 incl. 5% GST: net sales 1904.76, cost 800, margin 1104.76, expenses 500.
    assert by["2026-11-02"] == {
        "period": "2026-11-02", "sales": "1904.76", "cost": "800.00", "margin": "1104.76",
        "expenses": "500.00", "profit": "604.76",
    }  # fmt: skip
    assert by["2026-11-01"]["profit"] == "0.00"
    assert by["2026-11-03"]["expenses"] == "250.00"  # the voided 9999 is not counted
    t = r["totals"]
    assert (t["sales"], t["cost"], t["expenses"]) == ("2857.14", "1200.00", "750.00")
    assert D(t["profit"]) == D(t["margin"]) - D("750.00")
    assert [(c["category"], c["amount"]) for c in r["meta"]["by_category"]] == [
        ("Rent", "500.00"), ("Electricity, water, internet", "250.00"),
    ]  # fmt: skip
    assert client.get("/reports/profit-loss.csv", headers=owner).status_code == 200
    assert client.get("/reports/profit-loss.pdf", headers=owner).content.startswith(b"%PDF")
    # Other reports can be read without expense access, but this one cannot.
    manager = make_user("Manager", "mgr2@example.com", [store_id])
    assert client.get("/reports/sales", headers=manager).status_code == 200
    assert client.get("/reports/profit-loss", headers=manager).status_code == 403


def test_system_roles_are_brought_up_to_date(client: TestClient, owner: dict[str, str]) -> None:
    """An existing business whose roles predate a permission gets it from the migration step."""
    with SessionLocal() as db:
        owner_role = db.scalars(
            select(Role).where(Role.name == "Owner", Role.is_system.is_(True))
        ).one()
        manager_role = db.scalars(
            select(Role).where(Role.name == "Manager", Role.is_system.is_(True))
        ).one()
        for code in ("expense:read", "return:override"):
            perm = db.scalars(select(Permission).where(Permission.code == code)).one()
            db.execute(
                delete(RolePermission).where(
                    RolePermission.role_id == owner_role.id, RolePermission.permission_id == perm.id
                )
            )
        db.commit()
        assert grant_missing_defaults(db) == 2
        db.commit()
        assert grant_missing_defaults(db) == 0  # idempotent
        have = set(
            db.scalars(
                select(Permission.code)
                .join(RolePermission, RolePermission.permission_id == Permission.id)
                .where(RolePermission.role_id == manager_role.id)
            )
        )
        assert (
            "expense:read" not in have and "return:override" in have
        )  # defaults, not "everything"
    assert client.get("/expenses", headers=owner).status_code == 200
