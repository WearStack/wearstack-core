"""loyalty points ledger, and points as a way of paying

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-29 15:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.orm import Session

from alembic import op
from app.services.rbac import grant_missing_defaults

revision: str = "0012"
down_revision: str | Sequence[str] | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "loyalty_ledger",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("points", sa.Integer(), nullable=False),
        sa.Column("balance_after", sa.Integer(), nullable=False),
        sa.Column("sale_id", sa.Uuid(), nullable=True),
        sa.Column("return_id", sa.Uuid(), nullable=True),
        sa.Column("note", sa.String(300), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("points <> 0", name=op.f("ck_loyalty_ledger_non_zero_points")),
        sa.CheckConstraint(
            "kind IN ('earn','redeem','reverse','adjust')", name=op.f("ck_loyalty_ledger_kind")
        ),
        sa.ForeignKeyConstraint(["business_id"], ["businesses.id"]),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
        sa.ForeignKeyConstraint(["sale_id"], ["sales.id"]),
        sa.ForeignKeyConstraint(["return_id"], ["sale_returns.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_loyalty_ledger")),
    )
    op.create_index(op.f("ix_loyalty_ledger_business_id"), "loyalty_ledger", ["business_id"])
    op.create_index(op.f("ix_loyalty_ledger_customer_id"), "loyalty_ledger", ["customer_id"])
    op.create_index(
        "uq_loyalty_earn_per_sale", "loyalty_ledger", ["sale_id"], unique=True,
        postgresql_where=sa.text("kind = 'earn'"),
    )  # fmt: skip
    op.create_index(
        "uq_loyalty_reverse_per_return", "loyalty_ledger", ["return_id"], unique=True,
        postgresql_where=sa.text("kind = 'reverse'"),
    )  # fmt: skip
    op.execute(
        "CREATE TRIGGER loyalty_ledger_append_only BEFORE UPDATE OR DELETE ON loyalty_ledger "
        "FOR EACH ROW EXECUTE FUNCTION prevent_modification()"
    )
    # Points can settle part of a sale.
    op.drop_constraint(op.f("ck_payments_method"), "payments", type_="check")
    op.create_check_constraint(
        op.f("ck_payments_method"),
        "payments",
        "method IN ('cash','upi','card','credit_note','points')",
    )
    grant_missing_defaults(Session(bind=op.get_bind()))


def downgrade() -> None:
    op.drop_constraint(op.f("ck_payments_method"), "payments", type_="check")
    op.create_check_constraint(
        op.f("ck_payments_method"), "payments", "method IN ('cash','upi','card','credit_note')"
    )
    op.execute("DROP TRIGGER loyalty_ledger_append_only ON loyalty_ledger")
    op.drop_table("loyalty_ledger")
