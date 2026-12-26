from datetime import UTC, datetime

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text, update
from sqlalchemy.orm import sessionmaker
from test_document_repositories import AUTHOR_ID, _new_document, _seed

from alembic import command
from warehouse_erp.configuration.infrastructure.models import DocumentNumberingModel
from warehouse_erp.documents.infrastructure.models import (
    IssuedDocumentNumberModel,
    StockReceiptModel,
    StockWriteOffModel,
)
from warehouse_erp.documents.infrastructure.repositories import SqlAlchemyStockReceiptRepository
from warehouse_erp.identity.infrastructure.models import UserModel


def test_numbering_migration_preserves_assigned_numbers_and_backfills_missing_ones(
    migration_database_url,
    monkeypatch,
):
    monkeypatch.setenv("APP_DATABASE_URL", migration_database_url)
    config = Config("alembic.ini")
    command.upgrade(config, "20261018_0011")
    engine = create_engine(migration_database_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime(2026, 10, 19, 12, tzinfo=UTC)
    try:
        with factory() as session:
            session.add(
                UserModel(
                    id=str(AUTHOR_ID),
                    auth0_subject="migration-test",
                    email="migration@example.test",
                    status="ACTIVE",
                    created_at=now,
                    updated_at=now,
                )
            )
            session.flush()
            warehouses, products, unit_id, reason_id = _seed(session, now, legacy=True)
            legacy = session.scalar(
                select(DocumentNumberingModel).where(
                    DocumentNumberingModel.document_type == "INITIAL_RECEIPT",
                )
            )
            legacy.prefix, legacy.numeric_width = "LEG-", 3
            session.execute(
                update(StockReceiptModel)
                .where(
                    StockReceiptModel.id.in_(
                        [
                            "00000000-0000-0000-0000-000000000064",
                            "00000000-0000-0000-0000-000000000065",
                        ]
                    )
                )
                .values(number="DUP")
            )
            session.commit()
        # Assigned duplicates require reconciliation, not silent renumbering or partial DDL.
        with pytest.raises(RuntimeError, match="duplicate"):
            command.upgrade(config, "head")
        assert "issued_document_numbers" not in inspect(engine).get_table_names()
        with factory() as session:
            session.execute(
                update(StockReceiptModel)
                .where(
                    StockReceiptModel.id == "00000000-0000-0000-0000-000000000064",
                )
                .values(number="LEG-2026-005")
            )
            session.execute(
                update(StockReceiptModel)
                .where(
                    StockReceiptModel.id == "00000000-0000-0000-0000-000000000065",
                )
                .values(number="A-1")
            )
            for model, value in [(StockReceiptModel, 102), (StockWriteOffModel, 202)]:
                session.execute(
                    update(model)
                    .where(model.id == f"00000000-0000-0000-0000-{value:012x}")
                    .values(number="SHARED")
                )
            session.execute(
                update(StockReceiptModel)
                .where(
                    StockReceiptModel.id == "00000000-0000-0000-0000-000000000067",
                )
                .values(number=None)
            )
            session.execute(
                update(StockWriteOffModel)
                .where(
                    StockWriteOffModel.id == "00000000-0000-0000-0000-0000000000c8",
                )
                .values(number=None)
            )
            before = session.execute(
                select(
                    StockReceiptModel.id, StockReceiptModel.created_at, StockReceiptModel.updated_at
                )
            ).all()
            session.commit()
        command.upgrade(config, "head")
        with factory() as session:
            new = session.scalar(
                select(DocumentNumberingModel).where(
                    DocumentNumberingModel.document_type == "STOCK_RECEIPT",
                )
            )
            legacy = session.scalar(
                select(DocumentNumberingModel).where(
                    DocumentNumberingModel.document_type == "INITIAL_RECEIPT",
                )
            )
            assert new.prefix == legacy.prefix == "LEG-"
            assert new.numeric_width == legacy.numeric_width == 3
            receipt = session.get(StockReceiptModel, "00000000-0000-0000-0000-000000000067")
            assert receipt.number == "LEG-2026-006"
            write_off = session.get(StockWriteOffModel, "00000000-0000-0000-0000-0000000000c8")
            assert write_off.number == "2026-000001"
            assert receipt.auto_number is not None
            assert "document_number_counters" not in inspect(engine).get_table_names()
            assert sorted(
                session.execute(
                    select(
                        StockReceiptModel.id,
                        StockReceiptModel.created_at,
                        StockReceiptModel.updated_at,
                    )
                ).all()
            ) == sorted(before)
            assert len(session.scalars(select(IssuedDocumentNumberModel)).all()) == 8
            assert (
                len(
                    session.scalars(
                        select(IssuedDocumentNumberModel).where(
                            IssuedDocumentNumberModel.number == "SHARED",
                        )
                    ).all()
                )
                == 2
            )
            repository = SqlAlchemyStockReceiptRepository(session)
            document = _new_document("receipt", warehouses[0], products, unit_id, reason_id)
            repository.save(document)
            assert repository.get(document.header.id).header.number == "LEG-005"
            session.commit()
        with pytest.raises(RuntimeError, match="issued-number history"):
            command.downgrade(config, "20261018_0011")
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == (
                "20261019_0013"
            )
    finally:
        engine.dispose()
