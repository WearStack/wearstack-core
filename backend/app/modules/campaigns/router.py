"""Marketing campaigns, consent first.

Who can be messaged: only customers who agreed to receive offers (the consent flag on the customer,
with a dated history) and who have a phone number. The list is fixed when the campaign is made, and
re-checked at the moment of sending, so someone who opts out in between is never messaged.

Sending: the shop's WhatsApp Business account sends the messages. Until a provider is connected,
each recipient gets a click-to-chat link with the message ready, plus a CSV export, and staff mark
messages as sent. The messages are plain, personal text; every one ends with how to opt out."""

import csv
import io
import re
import uuid
from datetime import UTC, datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import AuthContext, require_permission
from app.core.config import get_settings
from app.db.session import get_db
from app.models import Campaign, CampaignRecipient, Customer, User
from app.services import segments
from app.services.audit import record_audit
from app.services.consent import log_consent
from app.services.report_export import _safe_cell

router = APIRouter(tags=["campaigns"])
SEGMENT_IDS = {s[0] for s in segments.SEGMENTS}


class CampaignIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    segment_id: str
    # {name} is replaced by the customer's first name.
    message: str = Field(min_length=10, max_length=900)


class CampaignSummary(BaseModel):
    id: uuid.UUID
    name: str
    segment_id: str
    segment_label: str
    created_at: datetime
    in_segment: int
    excluded_no_consent: int
    excluded_no_phone: int
    recipients: int
    sent: int


class RecipientOut(BaseModel):
    id: uuid.UUID
    customer_id: uuid.UUID
    name: str
    phone: str
    status: str
    message: str
    whatsapp_url: str
    opted_out_since: bool
    sent_at: datetime | None


class CampaignDetail(CampaignSummary):
    message: str
    footer: str
    created_by_name: str | None
    recipient_list: list[RecipientOut]


class OptOutIn(BaseModel):
    note: str | None = Field(default=None, max_length=300)


def _first_name(full: str) -> str:
    return (full.strip().split() or ["there"])[0]


def render(message: str, name: str) -> str:
    """The text sent to one person: their first name, and always how to stop."""
    body = message.replace("{name}", _first_name(name)).strip()
    return f"{body}\n\n{get_settings().campaign_footer}"


def whatsapp_url(phone: str, text: str) -> str:
    digits = re.sub(r"\D", "", phone)
    if len(digits) == 10:  # an Indian mobile number written without the country code
        digits = "91" + digits
    return f"https://wa.me/{digits}?text={quote(text)}"


def _label(segment_id: str) -> str:
    return segments.describe()[segment_id][0]


def _summary(db: Session, c: Campaign) -> CampaignSummary:
    total, sent = db.execute(
        select(
            func.count(CampaignRecipient.id),
            func.count(CampaignRecipient.id).filter(CampaignRecipient.status == "sent"),
        ).where(CampaignRecipient.campaign_id == c.id)
    ).one()
    return CampaignSummary(
        id=c.id, name=c.name, segment_id=c.segment_id, segment_label=_label(c.segment_id),
        created_at=c.created_at, in_segment=c.in_segment, excluded_no_consent=c.excluded_no_consent,
        excluded_no_phone=c.excluded_no_phone, recipients=int(total), sent=int(sent),
    )  # fmt: skip


def _get(db: Session, ctx: AuthContext, campaign_id: uuid.UUID) -> Campaign:
    c = db.get(Campaign, campaign_id)
    if c is None or c.business_id != ctx.business_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Campaign not found")
    return c


def _recipients(db: Session, c: Campaign) -> list[tuple[CampaignRecipient, bool]]:
    """Each recipient with whether they have agreed to offers RIGHT NOW (not when it was made)."""
    rows = db.execute(
        select(CampaignRecipient, Customer.marketing_consent)
        .join(Customer, Customer.id == CampaignRecipient.customer_id)
        .where(CampaignRecipient.campaign_id == c.id)
        .order_by(CampaignRecipient.name)
    ).all()
    return [(r, bool(consent)) for r, consent in rows]


@router.post("/campaigns", response_model=CampaignSummary, status_code=status.HTTP_201_CREATED)
def create_campaign(
    body: CampaignIn,
    ctx: AuthContext = Depends(require_permission("campaign:write")),
    db: Session = Depends(get_db),
) -> CampaignSummary:
    if body.segment_id not in SEGMENT_IDS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown segment")
    if "sale:read" not in ctx.permissions:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission to view sales")
    everyone = [
        m
        for m in segments.members(db, ctx.business_id, set(ctx.store_ids))
        if m.segment == body.segment_id
    ]
    consenting = [m for m in everyone if m.customer.marketing_consent]
    reachable = [m for m in consenting if m.customer.phone]
    limit = get_settings().campaign_max_recipients
    if len(reachable) > limit:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"{len(reachable)} people is more than one campaign allows ({limit}). "
            "Pick a smaller segment.",
        )
    campaign = Campaign(
        business_id=ctx.business_id,
        name=body.name.strip(),
        segment_id=body.segment_id,
        message=body.message.strip(),
        in_segment=len(everyone),
        excluded_no_consent=len(everyone) - len(consenting),
        excluded_no_phone=len(consenting) - len(reachable),
        created_by=ctx.user.id,
    )
    db.add(campaign)
    db.flush()
    for m in reachable:
        assert m.customer.phone is not None
        db.add(
            CampaignRecipient(
                campaign_id=campaign.id, customer_id=m.customer.id, name=m.customer.name,
                phone=m.customer.phone, status="ready",
            )
        )  # fmt: skip
    record_audit(
        db, business_id=ctx.business_id, user_id=ctx.user.id, action="campaign.created",
        entity_type="campaign", entity_id=campaign.id,
        after={
            "name": campaign.name, "segment": body.segment_id, "recipients": len(reachable),
            "excluded_no_consent": campaign.excluded_no_consent,
        },
    )  # fmt: skip
    db.commit()
    return _summary(db, campaign)


@router.get("/campaigns", response_model=list[CampaignSummary])
def list_campaigns(
    limit: int = Query(50, ge=1, le=200),
    ctx: AuthContext = Depends(require_permission("campaign:read")),
    db: Session = Depends(get_db),
) -> list[CampaignSummary]:
    rows = db.scalars(
        select(Campaign)
        .where(Campaign.business_id == ctx.business_id)
        .order_by(Campaign.created_at.desc())
        .limit(limit)
    )
    return [_summary(db, c) for c in rows]


@router.get("/campaigns/{campaign_id}", response_model=CampaignDetail)
def get_campaign(
    campaign_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("campaign:read")),
    db: Session = Depends(get_db),
) -> CampaignDetail:
    c = _get(db, ctx, campaign_id)
    creator = db.get(User, c.created_by)
    out = []
    for r, consenting in _recipients(db, c):
        text = render(c.message, r.name)
        out.append(
            RecipientOut(
                id=r.id, customer_id=r.customer_id, name=r.name, phone=r.phone, status=r.status,
                message=text, whatsapp_url=whatsapp_url(r.phone, text),
                opted_out_since=not consenting, sent_at=r.sent_at,
            )
        )  # fmt: skip
    return CampaignDetail(
        **_summary(db, c).model_dump(),
        message=c.message,
        footer=get_settings().campaign_footer,
        created_by_name=creator.full_name if creator else None,
        recipient_list=out,
    )


def _mark(db: Session, ctx: AuthContext, campaign: Campaign, only: uuid.UUID | None) -> int:
    now = datetime.now(UTC)
    done = 0
    for r, consenting in _recipients(db, campaign):
        if r.status != "ready" or (only is not None and r.id != only):
            continue
        if not consenting:
            if only is not None:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    f"{r.name} has opted out of offers since this campaign was made",
                )
            continue  # opted out in the meantime: never marked, never messaged
        r.status, r.sent_at, r.sent_by = "sent", now, ctx.user.id
        done += 1
    return done


@router.post(
    "/campaigns/{campaign_id}/recipients/{recipient_id}/sent", response_model=CampaignSummary
)
def mark_sent(
    campaign_id: uuid.UUID,
    recipient_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("campaign:write")),
    db: Session = Depends(get_db),
) -> CampaignSummary:
    c = _get(db, ctx, campaign_id)
    if _mark(db, ctx, c, recipient_id) == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That message is not waiting to be sent")
    db.commit()
    return _summary(db, c)


@router.post("/campaigns/{campaign_id}/mark-all-sent", response_model=CampaignSummary)
def mark_all_sent(
    campaign_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("campaign:write")),
    db: Session = Depends(get_db),
) -> CampaignSummary:
    c = _get(db, ctx, campaign_id)
    done = _mark(db, ctx, c, None)
    record_audit(
        db, business_id=ctx.business_id, user_id=ctx.user.id, action="campaign.sent",
        entity_type="campaign", entity_id=c.id, after={"marked_sent": done},
    )  # fmt: skip
    db.commit()
    return _summary(db, c)


@router.get("/campaigns/{campaign_id}/recipients.csv")
def export_recipients(
    campaign_id: uuid.UUID,
    ctx: AuthContext = Depends(require_permission("campaign:read")),
    db: Session = Depends(get_db),
) -> Response:
    """The messages still to send, only to people who have not opted out."""
    c = _get(db, ctx, campaign_id)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Name", "Phone", "Message", "WhatsApp link"])
    for r, consenting in _recipients(db, c):
        if r.status == "ready" and consenting:
            text = render(c.message, r.name)
            writer.writerow(
                [
                    _safe_cell(r.name, "text"),
                    r.phone,
                    _safe_cell(text, "text"),
                    whatsapp_url(r.phone, text),
                ]
            )
    return Response(
        "﻿" + out.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="campaign-{c.id}.csv"'},
    )


@router.post("/customers/{customer_id}/opt-out")
def opt_out(
    customer_id: uuid.UUID,
    body: OptOutIn,
    ctx: AuthContext = Depends(require_permission("customer:write")),
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    """The customer asked to stop (for example by replying STOP): no more offers, from now on."""
    customer = db.get(Customer, customer_id)
    if customer is None or customer.business_id != ctx.business_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Customer not found")
    if customer.marketing_consent:
        customer.marketing_consent = False
        customer.consent_at = None
        log_consent(
            db, business_id=ctx.business_id, customer_id=customer.id, granted=False,
            source="opt_out", user_id=ctx.user.id, note=body.note,
        )  # fmt: skip
        record_audit(
            db, business_id=ctx.business_id, user_id=ctx.user.id, action="customer.opted_out",
            entity_type="customer", entity_id=customer.id, after={"note": body.note},
        )  # fmt: skip
        db.commit()
    return {"marketing_consent": False}
