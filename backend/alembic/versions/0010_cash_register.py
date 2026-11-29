"""cash register sessions and entries

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-26 14:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

Total = sa.Numeric(14, 2)


def upgrade() -> None:
    op.create_table(
        "register_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("store_id", sa.Uuid(), nullable=False),
        sa.Column("opened_by", sa.Uuid(), nullable=False),
        sa.Column(
            "opened_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("opening_float", Total, nullable=False),
        sa.Column("closed_by", sa.Uuid(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expected_cash", Total, nullable=True),
        sa.Column("counted_cash", Total, nullable=True),
        sa.Column("variance", Total, nullable=True),
        sa.Column("close_note", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "opening_float >= 0", name=op.f("ck_register_sessions_non_negative_float")
        ),
        sa.CheckConstraint(
            "counted_cash IS NULL OR counted_cash >= 0",
            name=op.f("ck_register_sessions_non_negative_count"),
        ),
        sa.ForeignKeyConstraint(["business_id"], ["businesses.id"]),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"]),
        sa.ForeignKeyConstraint(["opened_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["closed_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_sessions")),
    )
    op.create_index(op.f("ix_register_sessions_business_id"), "register_sessions", ["business_id"])
    op.create_index(op.f("ix_register_sessions_store_id"), "register_sessions", ["store_id"])
    op.create_index(
        "uq_register_sessions_open_per_store",
        "register_sessions",
        ["store_id"],
        unique=True,
        postgresql_where=sa.text("closed_at IS NULL"),
    )

    op.create_table(
        "register_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("amount", Total, nullable=False),
        sa.Column("reason", sa.String(300), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_register_entries_positive_amount")),
        sa.CheckConstraint("kind IN ('pay_in','pay_out')", name=op.f("ck_register_entries_kind")),
        sa.ForeignKeyConstraint(["business_id"], ["businesses.id"]),
        sa.ForeignKeyConstraint(["session_id"], ["register_sessions.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_register_entries")),
    )
    op.create_index(op.f("ix_register_entries_business_id"), "register_entries", ["business_id"])
    op.create_index(op.f("ix_register_entries_session_id"), "register_entries", ["session_id"])
    op.execute(
        "CREATE TRIGGER register_entries_append_only BEFORE UPDATE OR DELETE ON register_entries "
        "FOR EACH ROW EXECUTE FUNCTION prevent_modification()"
    )
    # A closed shift is a record: it can be opened once and closed once, never changed after that.
    op.execute(
        """
        CREATE FUNCTION register_session_guard() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'register sessions cannot be deleted';
            END IF;
            IF OLD.closed_at IS NOT NULL THEN
                RAISE EXCEPTION 'a closed register session cannot be changed';
            END IF;
            IF NEW.opening_float <> OLD.opening_float OR NEW.opened_at <> OLD.opened_at
               OR NEW.opened_by <> OLD.opened_by OR NEW.store_id <> OLD.store_id THEN
                RAISE EXCEPTION 'only closing details can be set on a register session';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER register_sessions_guard BEFORE UPDATE OR DELETE ON register_sessions "
        "FOR EACH ROW EXECUTE FUNCTION register_session_guard()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER register_sessions_guard ON register_sessions")
    op.execute("DROP FUNCTION register_session_guard()")
    op.execute("DROP TRIGGER register_entries_append_only ON register_entries")
    op.drop_table("register_entries")
    op.drop_table("register_sessions")
