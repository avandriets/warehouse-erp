"""Create capitalization and write-off headers and lines, without posting.

Revision ID: 20261018_0011
Revises: 20261011_0010
"""

import sqlalchemy as sa

from alembic import op

revision = "20261018_0011"
down_revision = "20261011_0010"
branch_labels = None
depends_on = None


def _header_columns():
    return [
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("document_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("number", sa.String(64)),
        sa.Column(
            "author_id",
            sa.String(36),
            sa.ForeignKey("identity_users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "warehouse_id",
            sa.String(36),
            sa.ForeignKey("warehouses.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("comment", sa.Text()),
        sa.Column("status", sa.String(16), nullable=False, server_default="DRAFT"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def _line_columns(header_table):
    return [
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "document_id",
            sa.String(36),
            sa.ForeignKey(f"{header_table}.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "product_id",
            sa.String(36),
            sa.ForeignKey("catalog_products.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Numeric(24, 9), nullable=False),
        sa.Column(
            "unit_id",
            sa.String(36),
            sa.ForeignKey("catalog_units.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def _header_indexes(table):
    op.create_index(f"ix_{table}_warehouse_date", table, ["warehouse_id", "document_date", "id"])
    op.create_index(f"ix_{table}_number", table, ["number"])


def _line_constraints(prefix):
    return [
        sa.UniqueConstraint("document_id", "line_number", name=f"uq_{prefix}_number"),
        sa.UniqueConstraint("document_id", "product_id", name=f"uq_{prefix}_product"),
        sa.CheckConstraint("quantity > 0", name=f"ck_{prefix}_quantity"),
        sa.CheckConstraint("line_number > 0", name=f"ck_{prefix}_number"),
    ]


def upgrade():
    op.create_table(
        "stock_receipts",
        *_header_columns(),
        sa.CheckConstraint("status IN ('DRAFT', 'POSTED')", name="ck_stock_receipts_status"),
    )
    _header_indexes("stock_receipts")
    op.create_table(
        "stock_write_offs",
        *_header_columns(),
        sa.Column(
            "reason_id",
            sa.String(36),
            sa.ForeignKey("configuration_adjustment_reasons.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.CheckConstraint("status IN ('DRAFT', 'POSTED')", name="ck_stock_write_offs_status"),
    )
    _header_indexes("stock_write_offs")
    op.create_table(
        "stock_receipt_lines",
        *_line_columns("stock_receipts"),
        sa.Column("price", sa.Numeric(24, 9), nullable=False),
        sa.Column("amount", sa.Numeric(48, 18), sa.Computed("quantity * price", persisted=True)),
        *_line_constraints("stock_receipt_line"),
        sa.CheckConstraint("price >= 0", name="ck_stock_receipt_line_price"),
    )
    op.create_table(
        "stock_write_off_lines",
        *_line_columns("stock_write_offs"),
        *_line_constraints("stock_write_off_line"),
    )


def downgrade():
    op.drop_table("stock_write_off_lines")
    op.drop_table("stock_receipt_lines")
    op.drop_table("stock_write_offs")
    op.drop_table("stock_receipts")
