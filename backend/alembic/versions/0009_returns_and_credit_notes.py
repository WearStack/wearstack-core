"""returns, refunds and credit notes

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-26 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_APPEND_ONLY = ("sale_returns", "return_items", "refunds")
Total = sa.Numeric(14, 2)


def upgrade() -> None:
    op.create_table(
        "sale_returns",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("store_id", sa.Uuid(), nullable=False),
        sa.Column("original_sale_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("idempotency_key", sa.Uuid(), nullable=False),
        sa.Column("return_type", sa.String(10), nullable=False),
        sa.Column("reason_code", sa.String(20), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "issued_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("taxable_total", Total, nullable=False),
        sa.Column("cgst_total", Total, nullable=False),
        sa.Column("sgst_total", Total, nullable=False),
        sa.Column("igst_total", Total, nullable=False),
        sa.Column("round_off", Total, nullable=False),
        sa.Column("total", Total, nullable=False),
        sa.Column("exchange_sale_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "return_type IN ('return','exchange')", name=op.f("ck_sale_returns_type")
        ),
        sa.CheckConstraint(
            "reason_code IN ('wrong_size','defective','not_as_described','changed_mind','other')",
            name=op.f("ck_sale_returns_reason"),
        ),
        sa.CheckConstraint("total >= 0", name=op.f("ck_sale_returns_non_negative_total")),
        sa.ForeignKeyConstraint(["business_id"], ["businesses.id"]),
        sa.ForeignKeyConstraint(["store_id"], ["stores.id"]),
        sa.ForeignKeyConstraint(["original_sale_id"], ["sales.id"]),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["exchange_sale_id"], ["sales.id"]),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sale_returns")),
        sa.UniqueConstraint(
            "business_id", "idempotency_key", name="uq_sale_returns_idempotency_key"
        ),
    )
    for col in ("business_id", "store_id", "original_sale_id", "issued_at"):
        op.create_index(op.f(f"ix_sale_returns_{col}"), "sale_returns", [col])

    op.create_table(
        "return_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("return_id", sa.Uuid(), nullable=False),
        sa.Column("sale_item_id", sa.Uuid(), nullable=False),
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("restocked", sa.Boolean(), nullable=False),
        sa.Column("taxable_value", Total, nullable=False),
        sa.Column("cgst", Total, nullable=False),
        sa.Column("sgst", Total, nullable=False),
        sa.Column("igst", Total, nullable=False),
        sa.Column("line_total", Total, nullable=False),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_return_items_positive_quantity")),
        sa.ForeignKeyConstraint(["return_id"], ["sale_returns.id"]),
        sa.ForeignKeyConstraint(["sale_item_id"], ["sale_items.id"]),
        sa.ForeignKeyConstraint(["variant_id"], ["product_variants.id"]),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_return_items")),
    )
    op.create_index(op.f("ix_return_items_return_id"), "return_items", ["return_id"])
    op.create_index(op.f("ix_return_items_sale_item_id"), "return_items", ["sale_item_id"])

    op.create_table(
        "refunds",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("business_id", sa.Uuid(), nullable=False),
        sa.Column("return_id", sa.Uuid(), nullable=False),
        sa.Column("method", sa.String(10), nullable=False),
        sa.Column("amount", Total, nullable=False),
        sa.Column("reference", sa.String(100), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_refunds_positive_amount")),
        sa.CheckConstraint("method IN ('cash','upi','card')", name=op.f("ck_refunds_method")),
        sa.ForeignKeyConstraint(["business_id"], ["businesses.id"]),
        sa.ForeignKeyConstraint(["return_id"], ["sale_returns.id"]),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_refunds")),
    )
    op.create_index(op.f("ix_refunds_business_id"), "refunds", ["business_id"])
    op.create_index(op.f("ix_refunds_return_id"), "refunds", ["return_id"])

    # gst_documents: link a credit note to its return; one invoice per sale, many credit notes.
    # (The table is append-only, so the new column is only ever set when a row is inserted.)
    op.add_column("gst_documents", sa.Column("return_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_gst_documents_return_id_sale_returns"),
        "gst_documents",
        "sale_returns",
        ["return_id"],
        ["id"],
    )
    op.drop_constraint("uq_gst_documents_sale", "gst_documents", type_="unique")
    op.create_index(
        "uq_gst_documents_invoice_per_sale",
        "gst_documents",
        ["sale_id"],
        unique=True,
        postgresql_where=sa.text("doc_type = 'invoice'"),
    )
    op.create_index(
        "uq_gst_documents_return",
        "gst_documents",
        ["return_id"],
        unique=True,
        postgresql_where=sa.text("return_id IS NOT NULL"),
    )

    # An exchange invoice can be partly settled by the credit note ("credit_note" is 11 characters).
    # Lengthening a varchar is a catalogue-only change in Postgres: no rewrite, no trigger fires.
    op.alter_column("payments", "method", type_=sa.String(12), existing_type=sa.String(10))
    op.drop_constraint(op.f("ck_payments_method"), "payments", type_="check")
    op.create_check_constraint(
        op.f("ck_payments_method"), "payments", "method IN ('cash','upi','card','credit_note')"
    )

    for table in _APPEND_ONLY:
        op.execute(
            f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION prevent_modification()"
        )


def downgrade() -> None:
    for table in _APPEND_ONLY:
        op.execute(f"DROP TRIGGER {table}_append_only ON {table}")
    op.drop_constraint(op.f("ck_payments_method"), "payments", type_="check")
    op.alter_column("payments", "method", type_=sa.String(10), existing_type=sa.String(12))
    op.create_check_constraint(
        op.f("ck_payments_method"), "payments", "method IN ('cash','upi','card')"
    )
    op.drop_index("uq_gst_documents_return", table_name="gst_documents")
    op.drop_index("uq_gst_documents_invoice_per_sale", table_name="gst_documents")
    op.create_unique_constraint("uq_gst_documents_sale", "gst_documents", ["sale_id", "doc_type"])
    op.drop_constraint(
        op.f("fk_gst_documents_return_id_sale_returns"), "gst_documents", type_="foreignkey"
    )
    op.drop_column("gst_documents", "return_id")
    op.drop_table("refunds")
    op.drop_table("return_items")
    op.drop_table("sale_returns")
