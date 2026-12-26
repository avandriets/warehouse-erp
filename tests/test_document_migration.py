import pytest
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text

from alembic import command
from warehouse_erp.database import Base

DOCUMENT_TABLES = {
    "stock_receipts",
    "stock_receipt_lines",
    "stock_write_offs",
    "stock_write_off_lines",
    "issued_document_numbers",
}


def test_document_migrations_add_four_document_tables_and_numbering_and_match_models(
    migration_database_url,
    monkeypatch,
):
    monkeypatch.setenv("APP_DATABASE_URL", migration_database_url)
    config = Config("alembic.ini")
    command.upgrade(config, "20261011_0010")
    engine = create_engine(migration_database_url)
    try:
        original_tables = set(inspect(engine).get_table_names())
        with engine.connect() as connection:
            permission_count = connection.scalar(text("SELECT COUNT(*) FROM identity_permissions"))
        command.upgrade(config, "head")
        assert set(inspect(engine).get_table_names()) - original_tables == DOCUMENT_TABLES
        assert set(inspect(engine).get_sequence_names()) == {
            "stock_receipt_number_seq",
            "stock_write_off_number_seq",
        }
        with engine.connect() as connection:
            context = MigrationContext.configure(
                connection,
                opts={
                    "compare_type": True,
                    "include_object": lambda obj, name, kind, reflected, compared: (
                        kind != "table" or name in DOCUMENT_TABLES
                    ),
                },
            )
            assert compare_metadata(context, Base.metadata) == []
        command.downgrade(config, "20261011_0010")
        assert set(inspect(engine).get_table_names()) == original_tables
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT COUNT(*) FROM identity_permissions")) == (
                permission_count
            )
        command.upgrade(config, "head")
        assert DOCUMENT_TABLES <= set(inspect(engine).get_table_names())
        with engine.connect() as connection:
            connection.scalar(text("SELECT NEXT VALUE FOR stock_receipt_number_seq"))
            connection.rollback()
        with pytest.raises(RuntimeError, match="consumed document sequence"):
            command.downgrade(config, "20261019_0012")
    finally:
        engine.dispose()
