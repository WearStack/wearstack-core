import uuid

from sqlalchemy.orm import Session

from app.models import ConsentEvent


def log_consent(
    db: Session,
    *,
    business_id: uuid.UUID,
    customer_id: uuid.UUID,
    granted: bool,
    source: str,
    user_id: uuid.UUID | None,
    note: str | None = None,
) -> None:
    """Records that a customer agreed to, or stopped, receiving offers."""
    db.add(
        ConsentEvent(
            business_id=business_id, customer_id=customer_id, granted=granted, source=source,
            note=note, user_id=user_id,
        )
    )  # fmt: skip
