"""Continuous MariaDB sequences and immutable numeric document numbers.

Revision ID: 20261019_0013
Revises: 20261019_0012
"""

import sqlalchemy as sa

from alembic import op

revision = "20261019_0013"
down_revision = "20261019_0012"
branch_labels = None
depends_on = None

TYPES = {
    "STOCK_RECEIPT": ("stock_receipts", "stock_receipt_number_seq"),
    "STOCK_WRITE_OFF": ("stock_write_offs", "stock_write_off_number_seq"),
}
MAX_SEQUENCE = 10**18 - 1


def upgrade():
    connection = op.get_bind()
    op.add_column("issued_document_numbers", sa.Column("auto_number", sa.BigInteger()))
    for kind, (table, sequence) in TYPES.items():
        op.add_column(table, sa.Column("auto_number", sa.BigInteger()))
        # Keep every previously assigned display number, including deleted documents.
        # Numeric identifiers are new and assigned once in stable audit/UUID order.
        rows = (
            connection.execute(
                sa.text(
                    "SELECT document_id FROM issued_document_numbers WHERE document_type=:kind "
                    "ORDER BY assigned_at, document_id"
                ),
                {"kind": kind},
            )
            .scalars()
            .all()
        )
        for value, document_id in enumerate(rows, start=1):
            connection.execute(
                sa.text(
                    "UPDATE issued_document_numbers SET auto_number=:value "
                    "WHERE document_type=:kind AND document_id=:document_id"
                ),
                dict(value=value, kind=kind, document_id=document_id),
            )
            connection.execute(
                sa.text(f"UPDATE {table} SET auto_number=:value WHERE id=:document_id"),
                dict(value=value, document_id=document_id),
            )
        missing = connection.scalar(
            sa.text(f"SELECT COUNT(*) FROM {table} WHERE auto_number IS NULL")
        )
        if missing:
            raise RuntimeError("Every existing document must have issued-number history")
        op.execute(
            sa.text(
                f"CREATE SEQUENCE {sequence} START WITH {len(rows) + 1} "
                f"INCREMENT BY 1 MAXVALUE {MAX_SEQUENCE} CACHE 1000 NOCYCLE"
            )
        )
        op.alter_column(
            table,
            "auto_number",
            existing_type=sa.BigInteger(),
            nullable=False,
        )
        op.create_unique_constraint(f"uq_{table}_auto_number", table, ["auto_number"])
    op.alter_column(
        "issued_document_numbers", "auto_number", existing_type=sa.BigInteger(), nullable=False
    )
    op.create_unique_constraint(
        "uq_issued_auto_number", "issued_document_numbers", ["document_type", "auto_number"]
    )
    op.drop_table("document_number_counters")
    op.drop_column("configuration_numbering", "reset_annually")


def downgrade():
    connection = op.get_bind()
    if connection.scalar(sa.text("SELECT COUNT(*) FROM issued_document_numbers")):
        raise RuntimeError("Cannot discard issued-number history or assigned auto numbers")
    # Also refuse to rewind sequence values consumed by rolled-back attempts.
    for _table, sequence in TYPES.values():
        next_value = connection.scalar(sa.text(f"SELECT next_not_cached_value FROM {sequence}"))
        if next_value != 1:
            raise RuntimeError("Cannot discard consumed document sequence values")
    op.add_column(
        "configuration_numbering",
        sa.Column("reset_annually", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.alter_column(
        "configuration_numbering", "reset_annually", existing_type=sa.Boolean(), server_default=None
    )
    op.create_table(
        "document_number_counters",
        sa.Column(
            "document_type",
            sa.String(32),
            sa.ForeignKey("configuration_numbering.document_type", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("period", sa.Integer(), primary_key=True),
        sa.Column("last_value", sa.BigInteger(), nullable=False),
        sa.CheckConstraint(
            "last_value BETWEEN 0 AND 999999999999999999", name="ck_number_counter_value"
        ),
        sa.CheckConstraint("period BETWEEN 0 AND 9999", name="ck_number_counter_period"),
    )
    op.drop_constraint("uq_issued_auto_number", "issued_document_numbers", type_="unique")
    op.drop_column("issued_document_numbers", "auto_number")
    for table, sequence in TYPES.values():
        op.drop_constraint(f"uq_{table}_auto_number", table, type_="unique")
        op.drop_column(table, "auto_number")
        op.execute(sa.text(f"DROP SEQUENCE {sequence}"))
