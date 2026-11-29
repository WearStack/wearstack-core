"""expenses, and the permissions added since the roles were created

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-29 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.orm import Session

from alembic import op
from app.services.rbac import grant_missing_defaults

revision: str = "0011"
down_revision: str | Sequence[str] | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "expenses",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("store_id", sa.Uuid(), nullable=False),
        sa.Column("expense_date", sa.Date(), nullable=False),
        sa.Column("category", sa.String(20), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("description", sa.String(300), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("voided_by", sa.Uuid(), nullable=True),
        sa.Column("void_reason", sa.Text(), nullable=True),
        sa.CheckConstraint("amount > 0", name=op.f("ck_expenses_positive_amount")),
        sa.CheckConstraint(
            "category IN ('rent','salaries','utilities','marketing','transport','repairs',"
            "'supplies','fees','other')",
            name=op.f("ck_expenses_category"),
        ),
        sa.ForeignKeyConstraint(["business_id"], ["businesses.id"]),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"]),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["voided_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_expenses")),
    )
    op.create_index(op.f("ix_expenses_business_id"), "expenses", ["business_id"])
    op.create_index(op.f("ix_expenses_store_id"), "expenses", ["store_id"])
    op.create_index(op.f("ix_expenses_expense_date"), "expenses", ["expense_date"])
    op.execute(
        """
        CREATE FUNCTION expense_guard() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'expenses cannot be deleted: void them instead';
            END IF;
            IF OLD.voided_at IS NOT NULL THEN
                RAISE EXCEPTION 'a voided expense cannot be changed';
            END IF;
            IF NEW.business_id <> OLD.business_id OR NEW.store_id <> OLD.store_id
               OR NEW.expense_date <> OLD.expense_date OR NEW.category <> OLD.category
               OR NEW.amount <> OLD.amount OR NEW.description IS DISTINCT FROM OLD.description
               OR NEW.created_by <> OLD.created_by OR NEW.created_at <> OLD.created_at THEN
                RAISE EXCEPTION 'an expense can only be voided, not edited';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER expenses_guard BEFORE UPDATE OR DELETE ON expenses "
        "FOR EACH ROW EXECUTE FUNCTION expense_guard()"
    )

    # Roles created before a permission existed never received it (system roles are not editable,
    # so they should always match the defaults). Brings existing businesses up to date: this adds
    # the expense permissions and the return/register ones introduced in the previous release.
    db = Session(bind=op.get_bind())
    grant_missing_defaults(db)
    db.flush()


def downgrade() -> None:
    op.execute("DROP TRIGGER expenses_guard ON expenses")
    op.execute("DROP FUNCTION expense_guard()")
    op.drop_table("expenses")
