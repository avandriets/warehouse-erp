from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from test_document_repositories import _new_document, _queries, _seed

from warehouse_erp.configuration.infrastructure.models import (
    ConfigurationGuardModel,
    DocumentNumberingModel,
)
from warehouse_erp.documents.infrastructure.models import (
    IssuedDocumentNumberModel,
    StockReceiptLineModel,
    StockReceiptModel,
    StockWriteOffLineModel,
    StockWriteOffModel,
)
from warehouse_erp.documents.infrastructure.repositories import (
    SqlAlchemyStockReceiptRepository,
    SqlAlchemyStockWriteOffRepository,
)
from warehouse_erp.shared.errors import ConflictError, ValidationError


def _rule(session, kind, **changes):
    session.scalar(select(ConfigurationGuardModel).with_for_update())
    row = session.scalar(
        select(DocumentNumberingModel).where(
            DocumentNumberingModel.document_type == kind,
        )
    )
    for key, value in changes.items():
        setattr(row, key, value)


def test_sequence_numbers_are_continuous_immutable_and_survive_rollbacks(session_factory):
    now = datetime(2027, 1, 1, tzinfo=UTC)
    with session_factory() as session:
        warehouses, products, unit_id, reason_id = _seed(session, now)
        for kind in ["STOCK_RECEIPT", "STOCK_WRITE_OFF"]:
            _rule(session, kind, prefix="N-", numeric_width=3)
        session.commit()
    for kind, code, repo_type, model, line_model in [
        (
            "receipt",
            "STOCK_RECEIPT",
            SqlAlchemyStockReceiptRepository,
            StockReceiptModel,
            StockReceiptLineModel,
        ),
        (
            "write_off",
            "STOCK_WRITE_OFF",
            SqlAlchemyStockWriteOffRepository,
            StockWriteOffModel,
            StockWriteOffLineModel,
        ),
    ]:
        document = _new_document(kind, warehouses[0], products, unit_id, reason_id)
        with session_factory() as session:
            repository = repo_type(session)
            repository.save(document)
            saved = repository.get(document.header.id)
            assert (saved.header.auto_number, saved.header.number) == (5, "N-005")
            session.commit()
            with _queries(session.get_bind()) as queries:
                repository.save(document)  # Retry with no known server-owned numbers.
            assert not any("configuration_" in query or "nextval" in query for query in queries)
            later = replace(
                saved, header=replace(saved.header, document_date=datetime(2031, 2, 1, tzinfo=UTC))
            )
            repository.save(later)
            assert repository.get(saved.header.id).header.number == "N-005"
            for field, value in [("number", "OTHER"), ("auto_number", 123)]:
                with pytest.raises(ConflictError, match="number"):
                    repository.save(replace(saved, header=replace(saved.header, **{field: value})))
                session.rollback()
            session.execute(
                delete(line_model).where(line_model.document_id == str(saved.header.id))
            )
            session.execute(delete(model).where(model.id == str(saved.header.id)))
            session.commit()
            with pytest.raises(ConflictError, match="identity"):
                repository.save(document)
            session.rollback()
            # Changing year and prefix never resets the numeric sequence.
            _rule(session, code, prefix="NEW-")
            session.commit()
            fresh = replace(
                document,
                header=replace(
                    document.header, id=uuid4(), document_date=datetime(2035, 1, 1, tzinfo=UTC)
                ),
                lines=(),
            )
            repository.save(fresh)
            assert repository.get(fresh.header.id).header.auto_number == 6
            assert repository.get(fresh.header.id).header.number == "NEW-006"
            session.commit()
            failed = replace(fresh, header=replace(fresh.header, id=uuid4()))
            bad_line = replace(
                document.lines[0], id=uuid4(), document_id=failed.header.id, unit_id=uuid4()
            )
            with pytest.raises(IntegrityError):
                repository.save(replace(failed, lines=(bad_line,)))
            session.rollback()
            repository.save(failed)
            assert repository.get(failed.header.id).header.auto_number == 8  # 7 was consumed.
            session.commit()
            for fields in [{"number": "MANUAL"}, {"auto_number": 777}]:
                with pytest.raises(ValidationError, match="automatically"):
                    repository.save(
                        replace(fresh, header=replace(fresh.header, id=uuid4(), **fields))
                    )
                session.rollback()


def test_parallel_creation_and_same_uuid_retry(session_factory):
    with session_factory() as session:
        warehouses, products, unit_id, reason_id = _seed(session, datetime.now(UTC))
    barrier = Barrier(8)

    def save(kind, document, gate):
        gate.wait(timeout=20)
        repo_type = (
            SqlAlchemyStockReceiptRepository
            if kind == "receipt"
            else SqlAlchemyStockWriteOffRepository
        )
        with session_factory.begin() as session:
            repository = repo_type(session)
            repository.save(document)
            return kind, repository.get(document.header.id).header

    documents = [
        (kind, _new_document(kind, warehouses[0], products, unit_id, reason_id))
        for _ in range(4)
        for kind in ["receipt", "write_off"]
    ]
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = [executor.submit(save, kind, document, barrier) for kind, document in documents]
        results = [future.result(timeout=60) for future in futures]
    for kind in ["receipt", "write_off"]:
        assert sorted(header.auto_number for type_, header in results if type_ == kind) == [
            5,
            6,
            7,
            8,
        ]
    retry = _new_document("receipt", warehouses[0], products, unit_id, reason_id)
    barrier = Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(save, "receipt", retry, barrier) for _ in range(2)]
        headers = [future.result(timeout=60)[1] for future in futures]
        assert headers[0].auto_number == headers[1].auto_number
        assert headers[0].number == headers[1].number
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(IssuedDocumentNumberModel)) == 9


def test_uncommitted_creation_does_not_block_other_documents(session_factory):
    with session_factory() as session:
        warehouses, products, unit_id, reason_id = _seed(session, datetime.now(UTC))
    document = _new_document("receipt", warehouses[0], products, unit_id, reason_id)
    other = replace(document, header=replace(document.header, id=uuid4()), lines=())

    def save_other():
        with session_factory.begin() as session:
            SqlAlchemyStockReceiptRepository(session).save(other)

    with session_factory() as holding:
        repository = SqlAlchemyStockReceiptRepository(holding)
        repository.save(document)
        executor = ThreadPoolExecutor(max_workers=1)
        try:
            future = executor.submit(save_other)
            future.result(timeout=15)  # Must commit while the first transaction is still open.
        finally:
            holding.rollback()
            executor.shutdown(wait=True)
    with session_factory() as session:
        assert SqlAlchemyStockReceiptRepository(session).get(other.header.id) is not None
        assert SqlAlchemyStockReceiptRepository(session).get(document.header.id) is None


def test_sequence_exhaustion_does_not_cycle(session_factory):
    with session_factory() as session:
        warehouses, products, unit_id, reason_id = _seed(session, datetime.now(UTC))
        session.execute(text("ALTER SEQUENCE stock_receipt_number_seq MAXVALUE 5 RESTART WITH 5"))
        session.commit()
    first = _new_document("receipt", warehouses[0], products, unit_id, reason_id)
    with session_factory.begin() as session:
        repository = SqlAlchemyStockReceiptRepository(session)
        repository.save(first)
        assert repository.get(first.header.id).header.auto_number == 5
    with session_factory() as session:
        with pytest.raises(ValidationError, match="exhausted"):
            SqlAlchemyStockReceiptRepository(session).save(
                replace(first, header=replace(first.header, id=uuid4()), lines=())
            )
        session.rollback()
