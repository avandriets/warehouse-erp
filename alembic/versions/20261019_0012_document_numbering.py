"""Durable document numbers, independent sequences and immutable reservations.

Revision ID: 20261019_0012
Revises: 20261018_0011

Downgrade is refused once assigned numbers exist, including migrated legacy numbers.
"""

import re
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

import sqlalchemy as sa

from alembic import op

revision = "20261019_0012"
down_revision = "20261018_0011"
branch_labels = None
depends_on = None

TYPES = {"STOCK_RECEIPT": "stock_receipts", "STOCK_WRITE_OFF": "stock_write_offs"}
MAX_SEQUENCE = 10**18 - 1


def _settings_id(section):
    return str(uuid5(NAMESPACE_URL, f"warehouse-erp/configuration/{section}"))


def upgrade():
    connection = op.get_bind()
    metadata = sa.MetaData()
    headers = {
        kind: sa.Table(name, metadata, autoload_with=connection) for kind, name in TYPES.items()
    }
    # Refuse to silently renumber existing assigned numbers before any DDL is applied.
    for table in headers.values():
        duplicates = connection.execute(
            sa.select(table.c.number)
            .where(table.c.number.is_not(None))
            .group_by(table.c.number)
            .having(sa.func.count() > 1)
            .limit(1)
        ).first()
        if duplicates is not None:
            raise RuntimeError("Resolve duplicate document numbers before upgrading")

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
    op.create_table(
        "issued_document_numbers",
        sa.Column(
            "document_type",
            sa.String(32),
            sa.ForeignKey("configuration_numbering.document_type", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("number", sa.String(64), primary_key=True),
        sa.Column("document_id", sa.String(36), nullable=False),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("document_type", "document_id", name="uq_issued_number_document"),
    )
    rules = sa.Table("configuration_numbering", metadata, autoload_with=connection)
    accounting = sa.Table("configuration_accounting", metadata, autoload_with=connection)
    issued = sa.Table("issued_document_numbers", metadata, autoload_with=connection)
    counters = sa.Table("document_number_counters", metadata, autoload_with=connection)
    timezone = connection.scalar(sa.select(accounting.c.accounting_timezone))
    zone = ZoneInfo(timezone)
    now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    legacy = (
        connection.execute(
            sa.select(rules).where(
                rules.c.document_type == "INITIAL_RECEIPT",
            )
        )
        .mappings()
        .one()
    )
    for kind in TYPES:
        if connection.scalar(sa.select(rules.c.id).where(rules.c.document_type == kind)) is None:
            source = (
                legacy
                if kind == "STOCK_RECEIPT"
                else {
                    "prefix": "",
                    "numeric_width": 6,
                    "reset_annually": True,
                }
            )
            connection.execute(
                rules.insert().values(
                    id=_settings_id(f"numbering/{kind}"),
                    document_type=kind,
                    prefix=source["prefix"],
                    numeric_width=source["numeric_width"],
                    reset_annually=source["reset_annually"],
                    version=1,
                    created_at=now,
                    updated_at=now,
                    created_by=None,
                    updated_by=None,
                )
            )

    for kind, table in headers.items():
        rule = (
            connection.execute(
                sa.select(rules).where(
                    rules.c.document_type == kind,
                )
            )
            .mappings()
            .one()
        )
        sequence_by_period = {}
        pattern = re.compile(
            re.escape(rule["prefix"])
            + (
                r"(?P<year>[0-9]{4})-(?P<value>[0-9]+)"
                if rule["reset_annually"]
                else r"(?P<value>[0-9]+)"
            )
        )
        rows = (
            connection.execute(
                sa.select(table).order_by(
                    table.c.document_date,
                    table.c.id,
                )
            )
            .mappings()
            .all()
        )
        for row in rows:
            if row["number"] is not None:
                connection.execute(
                    issued.insert().values(
                        document_type=kind,
                        number=row["number"],
                        document_id=row["id"],
                        assigned_at=row["created_at"],
                    )
                )
                match = pattern.fullmatch(row["number"])
                if match is not None:
                    value = int(match["value"])
                    period = int(match["year"]) if rule["reset_annually"] else 0
                    if 0 <= value <= MAX_SEQUENCE and 0 <= period <= 9999:
                        sequence_by_period[period] = max(sequence_by_period.get(period, 0), value)
        for row in rows:
            if row["number"] is not None:
                continue
            period = (
                row["document_date"].replace(tzinfo=UTC).astimezone(zone).year
                if rule["reset_annually"]
                else 0
            )
            sequence = sequence_by_period.get(period, 0)
            while True:
                sequence += 1
                if sequence > MAX_SEQUENCE:
                    raise RuntimeError("Document number sequence exhausted during migration")
                year = f"{period:04d}-" if rule["reset_annually"] else ""
                number = f"{rule['prefix']}{year}{sequence:0{rule['numeric_width']}d}"
                if (
                    connection.scalar(
                        sa.select(issued.c.number).where(
                            issued.c.document_type == kind,
                            issued.c.number == number,
                        )
                    )
                    is None
                ):
                    break
            sequence_by_period[period] = sequence
            connection.execute(
                issued.insert().values(
                    document_type=kind,
                    number=number,
                    document_id=row["id"],
                    assigned_at=now,
                )
            )
            connection.execute(table.update().where(table.c.id == row["id"]).values(number=number))
        for period, value in sorted(sequence_by_period.items()):
            connection.execute(
                counters.insert().values(
                    document_type=kind,
                    period=period,
                    last_value=value,
                )
            )
        op.alter_column(table.name, "number", existing_type=sa.String(64), nullable=False)
        op.drop_index(f"ix_{table.name}_number", table_name=table.name)
        op.create_unique_constraint(f"uq_{table.name}_number", table.name, ["number"])


def downgrade():
    connection = op.get_bind()
    metadata = sa.MetaData()
    issued = sa.Table("issued_document_numbers", metadata, autoload_with=connection)
    if connection.scalar(sa.select(sa.func.count()).select_from(issued)):
        raise RuntimeError(
            "Cannot discard issued-number history; downgrade requires an empty registry"
        )
    for table in TYPES.values():
        op.drop_constraint(f"uq_{table}_number", table, type_="unique")
        op.create_index(f"ix_{table}_number", table, ["number"])
        op.alter_column(table, "number", existing_type=sa.String(64), nullable=True)
    op.drop_table("issued_document_numbers")
    op.drop_table("document_number_counters")
    rules = sa.Table("configuration_numbering", metadata, autoload_with=connection)
    connection.execute(rules.delete().where(rules.c.document_type.in_(list(TYPES))))
