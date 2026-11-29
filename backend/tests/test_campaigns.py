"""Consent-first campaigns."""

import csv
import io
from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models import ConsentEvent
from tests.test_loyalty import old_sale

FOOTER = get_settings().campaign_footer


def person(
    client: TestClient,
    owner: dict[str, str],
    name: str,
    phone: str | None,
    consent: bool,
    days: int = 100,
) -> str:
    """A customer who last bought `days` days ago (100 = lapsed)."""
    body: dict[str, Any] = {"name": name, "marketing_consent": consent}
    if phone:
        body["phone"] = phone
    res = client.post("/customers", headers=owner, json=body)
    assert res.status_code == 201, res.text
    cid = str(res.json()["id"])
    old_sale(client, owner, cid, days, "700.00")
    return cid


@pytest.fixture
def lapsed(client: TestClient, owner: dict[str, str]) -> dict[str, str]:
    return {
        "ok": person(client, owner, "Meena Kapoor", "9876500001", True),
        "other": person(client, owner, "Ravi Shah", "9876500002", True),
        "no_phone": person(client, owner, "Sunil Nair", None, True),
        "no_consent": person(client, owner, "Tara Das", "9876500003", False),
    }


def make(client: TestClient, who: dict[str, str], segment: str = "lapsed", **kw: Any) -> Any:
    body = {
        "name": "Win back", "segment_id": segment,
        "message": "Hi {name}, we have new arrivals. Come and see!", **kw,
    }  # fmt: skip
    return client.post("/campaigns", headers=who, json=body)


def test_only_consenting_customers_with_a_phone_are_included(
    client: TestClient, owner: dict[str, str], lapsed: dict[str, str]
) -> None:
    res = make(client, owner)
    assert res.status_code == 201, res.text
    c = res.json()
    assert (c["in_segment"], c["recipients"], c["sent"]) == (4, 2, 0)
    assert (c["excluded_no_consent"], c["excluded_no_phone"]) == (1, 1)
    assert c["segment_label"] == "Lapsed"
    detail = client.get(f"/campaigns/{c['id']}", headers=owner).json()
    assert [r["name"] for r in detail["recipient_list"]] == ["Meena Kapoor", "Ravi Shah"]
    assert detail["footer"] == FOOTER and detail["created_by_name"]


def test_messages_are_personal_end_with_how_to_stop_and_have_a_whatsapp_link(
    client: TestClient, owner: dict[str, str], lapsed: dict[str, str]
) -> None:
    c = make(client, owner).json()
    r = client.get(f"/campaigns/{c['id']}", headers=owner).json()["recipient_list"][0]
    assert r["message"] == f"Hi Meena, we have new arrivals. Come and see!\n\n{FOOTER}"
    # A 10-digit Indian number gets the country code; the text is URL-encoded.
    assert r["whatsapp_url"] == f"https://wa.me/919876500001?text={quote(r['message'])}"
    assert r["status"] == "ready" and r["opted_out_since"] is False


def test_validation_and_limits(
    client: TestClient,
    owner: dict[str, str],
    lapsed: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert make(client, owner, message="too short").status_code == 422
    assert make(client, owner, name="x").status_code == 422
    assert make(client, owner, segment="everyone").status_code == 422
    monkeypatch.setattr(get_settings(), "campaign_max_recipients", 1)
    res = make(client, owner)
    assert res.status_code == 422 and "more than one campaign allows" in res.json()["detail"]
    assert client.get("/campaigns", headers=owner).json() == []  # nothing half-made


def test_someone_who_opts_out_after_the_list_is_made_is_never_messaged(
    client: TestClient, owner: dict[str, str], lapsed: dict[str, str]
) -> None:
    c = make(client, owner).json()
    res = client.post(
        f"/customers/{lapsed['other']}/opt-out", headers=owner, json={"note": "Replied STOP"}
    )
    assert res.status_code == 200 and res.json() == {"marketing_consent": False}
    detail = client.get(f"/campaigns/{c['id']}", headers=owner).json()
    by = {r["name"]: r for r in detail["recipient_list"]}
    assert (
        by["Ravi Shah"]["opted_out_since"] is True
        and by["Meena Kapoor"]["opted_out_since"] is False
    )

    rows = list(
        csv.reader(
            io.StringIO(
                client.get(f"/campaigns/{c['id']}/recipients.csv", headers=owner).text.lstrip("﻿")
            )
        )
    )
    assert [r[0] for r in rows] == [
        "Name",
        "Meena Kapoor",
    ]  # the opted-out customer is not exported

    blocked = client.post(
        f"/campaigns/{c['id']}/recipients/{by['Ravi Shah']['id']}/sent", headers=owner
    )
    assert blocked.status_code == 409 and "opted out" in blocked.json()["detail"]
    done = client.post(f"/campaigns/{c['id']}/mark-all-sent", headers=owner).json()
    assert (done["recipients"], done["sent"]) == (2, 1)  # only the one who still consents
    after = client.get(f"/campaigns/{c['id']}", headers=owner).json()
    assert {r["name"]: r["status"] for r in after["recipient_list"]} == {
        "Meena Kapoor": "sent", "Ravi Shah": "ready",
    }  # fmt: skip


def test_marking_messages_as_sent(
    client: TestClient, owner: dict[str, str], lapsed: dict[str, str]
) -> None:
    c = make(client, owner).json()
    first = client.get(f"/campaigns/{c['id']}", headers=owner).json()["recipient_list"][0]
    url = f"/campaigns/{c['id']}/recipients/{first['id']}/sent"
    assert client.post(url, headers=owner).json()["sent"] == 1
    assert client.post(url, headers=owner).status_code == 404  # already sent
    assert client.post(f"/campaigns/{c['id']}/mark-all-sent", headers=owner).json()["sent"] == 2
    listed = client.get("/campaigns", headers=owner).json()
    assert [(x["recipients"], x["sent"]) for x in listed] == [(2, 2)]
    log = client.get("/audit-logs", headers=owner, params={"action_prefix": "campaign."}).json()
    assert {x["action"] for x in log} == {"campaign.created", "campaign.sent"}


def test_consent_is_recorded_with_its_history(client: TestClient, owner: dict[str, str]) -> None:
    res = client.post(
        "/customers", headers=owner,
        json={"name": "Uma", "phone": "9876511111", "marketing_consent": True},
    )  # fmt: skip
    cid = res.json()["id"]
    client.patch(f"/customers/{cid}", headers=owner, json={"marketing_consent": False})
    client.patch(f"/customers/{cid}", headers=owner, json={"marketing_consent": True})
    client.patch(f"/customers/{cid}", headers=owner, json={"name": "Uma K"})  # not a consent change
    client.post(f"/customers/{cid}/opt-out", headers=owner, json={"note": "Phoned to say stop"})
    client.post(f"/customers/{cid}/opt-out", headers=owner, json={})  # already out: nothing new
    with SessionLocal() as db:
        events = db.scalars(select(ConsentEvent).order_by(ConsentEvent.created_at)).all()
        assert [(e.granted, e.source) for e in events] == [
            (True, "created"), (False, "updated"), (True, "updated"), (False, "opt_out"),
        ]  # fmt: skip
        assert events[-1].note == "Phoned to say stop" and events[-1].user_id is not None
    with SessionLocal() as db, pytest.raises(DBAPIError):  # the history cannot be rewritten
        db.execute(text("UPDATE consent_events SET granted = true"))
        db.commit()


def test_csv_is_safe_to_open_in_a_spreadsheet(client: TestClient, owner: dict[str, str]) -> None:
    person(client, owner, '=HYPERLINK("http://evil")', "9876522222", True)
    c = make(client, owner).json()
    body = client.get(f"/campaigns/{c['id']}/recipients.csv", headers=owner).text.lstrip("﻿")
    cell = list(csv.reader(io.StringIO(body)))[1][0]
    assert cell.startswith("'=")  # kept as text, not run as a formula


def test_permissions(
    client: TestClient, owner: dict[str, str], lapsed: dict[str, str], make_user: Any, store_id: str
) -> None:
    cashier = make_user("Cashier", "cashcamp@example.com", [store_id])
    assert client.get("/campaigns", headers=cashier).status_code == 403
    assert make(client, cashier).status_code == 403
    manager = make_user("Manager", "mgrcamp@example.com", [store_id])  # marketing is a manager task
    assert make(client, manager).status_code == 201
    assert client.get("/campaigns", headers=manager).status_code == 200
    assert (
        client.get(f"/campaigns/{lapsed['ok']}", headers=owner).status_code == 404
    )  # not a campaign
