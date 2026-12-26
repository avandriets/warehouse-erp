from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import MetaData, Table, event, update
from sqlalchemy.exc import IntegrityError

from warehouse_erp.catalog.infrastructure.models import CategoryModel, ProductModel, UnitModel
from warehouse_erp.configuration.infrastructure.models import AdjustmentReasonModel
from warehouse_erp.documents.domain.base import DocumentStatus
from warehouse_erp.documents.domain.repositories import DocumentFilters
from warehouse_erp.documents.domain.stock_receipt import (
    StockReceiptDocument,
    StockReceiptHeader,
    StockReceiptLine,
)
from warehouse_erp.documents.domain.stock_write_off import (
    StockWriteOffDocument,
    StockWriteOffHeader,
    StockWriteOffLine,
)
from warehouse_erp.documents.infrastructure.models import (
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
from warehouse_erp.warehouse.infrastructure.models import WarehouseModel

AUTHOR_ID = UUID("00000000-0000-0000-0000-000000000001")


@contextmanager
def _queries(engine):
    statements = []

    def record(connection, cursor, statement, parameters, context, executemany):
        statements.append(statement.lower())

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


def _seed(session, now, *, legacy=False):
    dates = dict(created_at=now - timedelta(days=1), updated_at=now)
    warehouses = [uuid4(), uuid4()]
    category_id, unit_id, reason_id = uuid4(), uuid4(), uuid4()
    session.add_all(
        [
            CategoryModel(id=str(category_id), code="DOC", name="Category", active=True, **dates),
            UnitModel(
                id=str(unit_id),
                code="KG",
                name="Kilogram",
                symbol="kg",
                dimension="MASS",
                precision=6,
                active=True,
                **dates,
            ),
            AdjustmentReasonModel(
                id=str(reason_id),
                code="COUNT",
                name="Shortage",
                active=True,
                operation="WRITE_OFF",
                **dates,
            ),
        ]
    )
    for index, warehouse_id in enumerate(warehouses):
        session.add(
            WarehouseModel(
                id=str(warehouse_id),
                code=f"W{index}",
                name=f"Warehouse {index}",
                active=True,
                created_by=str(AUTHOR_ID),
                updated_by=str(AUTHOR_ID),
                **dates,
            )
        )
    session.flush()
    products = [uuid4(), uuid4()]
    for index, product_id in enumerate(products):
        session.add(
            ProductModel(
                id=str(product_id),
                code=f"P{index}",
                name=f"Product {index}",
                active=True,
                category_id=str(category_id),
                storage_unit_id=str(unit_id),
                **dates,
            )
        )
    session.flush()
    for model, line_model, base in [
        (StockReceiptModel, StockReceiptLineModel, 100),
        (StockWriteOffModel, StockWriteOffLineModel, 200),
    ]:
        for index in range(4):
            document_id = UUID(int=base + index)
            fields = dict(
                id=str(document_id),
                document_date=now if index else now - timedelta(days=2),
                number=["A_0", "A-1", "A%2", "EMPTY"][index],
                status="POSTED" if index == 1 else "DRAFT",
                author_id=str(AUTHOR_ID),
                warehouse_id=str(warehouses[index // 2]),
                comment="Inventory",
                **dates,
            )
            if model is StockWriteOffModel:
                fields["reason_id"] = str(reason_id)
            if legacy:
                table = Table(model.__tablename__, MetaData(), autoload_with=session.connection())
                session.execute(table.insert().values(**fields))
            else:
                session.add(model(**fields))
            session.flush()
            if index == 0:
                for number in [2, 1]:
                    values = dict(
                        id=str(uuid4()),
                        document_id=str(document_id),
                        product_id=str(products[number - 1]),
                        unit_id=str(unit_id),
                        line_number=number,
                        quantity=Decimal("0.123456789"),
                        **dates,
                    )
                    if line_model is StockReceiptLineModel:
                        values["price"] = Decimal("1.000000001")
                    session.add(line_model(**values))
    session.commit()
    return warehouses, products, unit_id, reason_id


def test_document_read_repositories_return_headers_or_complete_documents(session_factory):
    now = datetime(2026, 10, 18, 12, tzinfo=UTC)
    with session_factory() as session:
        warehouses, products, unit_id, reason_id = _seed(session, now)

    loaded = []
    with session_factory() as session:
        for repository, header_type, base in [
            (SqlAlchemyStockReceiptRepository(session), StockReceiptHeader, 100),
            (SqlAlchemyStockWriteOffRepository(session), StockWriteOffHeader, 200),
        ]:
            with _queries(session.get_bind()) as statements:
                headers = repository.list_headers()
            assert len(statements) == 1
            assert "_lines" not in statements[0]
            assert all(
                type(header) is header_type and not hasattr(header, "lines") for header in headers
            )
            assert [header.id for header in headers] == [UUID(int=base + i) for i in [3, 2, 1, 0]]
            assert headers[2].status is DocumentStatus.POSTED
            assert headers[2].created_at == now - timedelta(days=1)
            assert headers[2].updated_at == now
            assert headers[2].author_id == AUTHOR_ID
            assert headers[2].document_date == now
            assert repository.count_headers() == 4
            assert repository.list_headers(limit=1, offset=1) == headers[1:2]
            assert repository.list_headers(offset=4) == []

            for filters, expected in [
                (DocumentFilters(warehouse_id=warehouses[0]), 2),
                (DocumentFilters(status=DocumentStatus.POSTED), 1),
                (DocumentFilters(q=" _ "), 1),
                (DocumentFilters(q="%"), 1),
                (DocumentFilters(q="  "), 4),
                (DocumentFilters(date_from=now), 3),
                (DocumentFilters(date_to=now - timedelta(days=1)), 1),
                (DocumentFilters(date_from=now, date_to=now), 3),
                (DocumentFilters(date_from=now.astimezone(timezone(timedelta(hours=2)))), 3),
                (DocumentFilters(allowed_warehouse_ids=frozenset()), 0),
                (DocumentFilters(allowed_warehouse_ids=frozenset([warehouses[0]])), 2),
                (
                    DocumentFilters(
                        warehouse_id=warehouses[1],
                        allowed_warehouse_ids=frozenset([warehouses[0]]),
                    ),
                    0,
                ),
                (DocumentFilters(warehouse_id=warehouses[0], status=DocumentStatus.POSTED), 1),
            ]:
                assert len(repository.list_headers(filters=filters)) == expected
                assert repository.count_headers(filters=filters) == expected

            with _queries(session.get_bind()) as statements:
                document = repository.get(UUID(int=base))
            assert len(statements) == 2
            assert "_lines" in statements[1]
            assert document.header == headers[-1]
            assert [line.line_number for line in document.lines] == [1, 2]
            assert [line.product_id for line in document.lines] == products
            assert all(line.document_id == document.header.id for line in document.lines)
            assert all(line.unit_id == unit_id for line in document.lines)
            assert all(line.created_at == now - timedelta(days=1) for line in document.lines)
            assert all(line.updated_at == now for line in document.lines)
            if header_type is StockReceiptHeader:
                assert document.lines[0].amount == Decimal("0.123456789123456789")
            else:
                assert document.header.reason_id == reason_id
            assert repository.get(UUID(int=base + 1)).header.status is DocumentStatus.POSTED
            assert repository.get(UUID(int=base + 3)).lines == ()
            assert repository.get(uuid4()) is None
            loaded.append(document)

            for page in [{"limit": 0}, {"limit": 101}, {"offset": -1}, {"limit": True}]:
                with pytest.raises(ValidationError):
                    repository.list_headers(**page)
            invalid = DocumentFilters(date_from=now, date_to=now - timedelta(days=1))
            with pytest.raises(ValidationError, match="date_from"):
                repository.list_headers(filters=invalid)
            with pytest.raises(ValidationError, match="date_from"):
                repository.count_headers(filters=invalid)

    # Domain objects remain fully usable after their SQLAlchemy session is closed.
    assert all(len(document.lines) == 2 for document in loaded)
    assert all(document.lines[0].quantity == Decimal("0.123456789") for document in loaded)


def _new_document(kind, warehouse_id, products, unit_id, reason_id):
    fields = dict(
        document_date=datetime(2026, 10, 18, 12, tzinfo=UTC),
        author_id=AUTHOR_ID,
        warehouse_id=warehouse_id,
        number=None,
    )
    if kind == "receipt":
        header = StockReceiptHeader(**fields)
        line_type, document_type = StockReceiptLine, StockReceiptDocument
    else:
        header = StockWriteOffHeader(reason_id=reason_id, **fields)
        line_type, document_type = StockWriteOffLine, StockWriteOffDocument
    lines = []
    for index, product_id in enumerate(products):
        values = dict(
            document_id=header.id,
            product_id=product_id,
            quantity=Decimal("2.5"),
            unit_id=unit_id,
            line_number=index + 1,
        )
        if kind == "receipt":
            values["price"] = Decimal("12.34")
        lines.append(line_type(**values))
    return document_type(header=header, lines=tuple(lines))


def test_whole_document_saves_preserve_identity_and_synchronize_draft_lines(
    session_factory,
    monkeypatch,
):
    now = datetime(2026, 10, 18, 12, tzinfo=UTC)
    clock = [now]
    monkeypatch.setattr(
        "warehouse_erp.documents.infrastructure.persistence.utc_now",
        lambda: clock[0],
    )
    with session_factory() as session:
        warehouses, products, unit_id, reason_id = _seed(session, now)
    for kind, repository_type in [
        ("receipt", SqlAlchemyStockReceiptRepository),
        ("write_off", SqlAlchemyStockWriteOffRepository),
    ]:
        clock[0] = now
        document = _new_document(kind, warehouses[0], products, unit_id, reason_id)
        with session_factory() as session:
            repository = repository_type(session)
            repository.save(document)
            saved = repository.get(document.header.id)
            assert saved.header.created_at == saved.header.updated_at == now
            assert all(line.created_at == line.updated_at == now for line in saved.lines)
            assert [line.id for line in saved.lines] == [line.id for line in document.lines]
            # save() flushes but does not commit: another transaction cannot see the draft.
            with session_factory() as observer:
                assert repository_type(observer).get(document.header.id) is None
            session.commit()

            # Audit fields from the incoming object do not override stored server timestamps.
            clock[0] = now + timedelta(seconds=1)
            forged = replace(
                saved,
                header=replace(
                    saved.header,
                    created_at=clock[0],
                    updated_at=clock[0],
                ),
            )
            repository.save(forged)
            assert repository.get(saved.header.id) == saved  # No-op does not touch audit dates.

            edited = replace(
                saved,
                header=replace(saved.header, comment="Count correction", created_at=clock[0]),
                lines=(
                    replace(saved.lines[0], quantity=Decimal("3"), created_at=clock[0]),
                    saved.lines[1],
                ),
            )
            repository.save(edited)
            changed = repository.get(saved.header.id)
            assert changed.header.created_at == now
            assert changed.header.updated_at == clock[0]
            assert changed.lines[0].created_at == now
            assert changed.lines[0].updated_at == clock[0]
            assert changed.lines[1] == saved.lines[1]
            if kind == "receipt":
                assert changed.lines[0].amount == Decimal("37.02")
            else:
                assert changed.header.reason_id == reason_id
            session.commit()

            # Swapping line numbers must not collide with the unique index.
            clock[0] += timedelta(seconds=1)
            repository.save(
                replace(
                    changed,
                    lines=tuple(
                        replace(line, line_number=3 - line.line_number) for line in changed.lines
                    ),
                )
            )
            reordered = repository.get(saved.header.id)
            assert [line.id for line in reordered.lines] == [
                line.id for line in changed.lines[::-1]
            ]
            assert all(line.created_at == now for line in reordered.lines)

            # Product swaps preserve line UUIDs and creation times too.
            clock[0] += timedelta(seconds=1)
            repository.save(
                replace(
                    reordered,
                    lines=(
                        replace(reordered.lines[0], product_id=reordered.lines[1].product_id),
                        replace(reordered.lines[1], product_id=reordered.lines[0].product_id),
                    ),
                )
            )
            swapped = repository.get(saved.header.id)
            assert [line.id for line in swapped.lines] == [line.id for line in reordered.lines]
            assert [line.product_id for line in swapped.lines] == [
                line.product_id for line in reordered.lines[::-1]
            ]
            assert all(line.created_at == now for line in swapped.lines)
            session.commit()

            clock[0] += timedelta(seconds=1)
            new_line = replace(swapped.lines[1], id=uuid4())
            repository.save(replace(swapped, lines=(swapped.lines[0], new_line)))
            replaced = repository.get(saved.header.id)
            assert replaced.lines[0] == swapped.lines[0]
            assert replaced.lines[1].id == new_line.id
            assert replaced.lines[1].created_at == replaced.lines[1].updated_at == clock[0]
            assert replaced.header.updated_at == clock[0]
            clock[0] += timedelta(seconds=1)
            repository.save(replace(replaced, lines=()))
            empty = repository.get(saved.header.id)
            assert empty.lines == ()
            assert empty.header.created_at == now
            assert empty.header.updated_at == clock[0]
            session.commit()


def test_document_save_guards_and_transaction_rollback(session_factory):
    now = datetime(2026, 10, 18, 12, tzinfo=UTC)
    with session_factory() as session:
        warehouses, products, unit_id, reason_id = _seed(session, now)
    for kind, repository_type, model_type, base in [
        ("receipt", SqlAlchemyStockReceiptRepository, StockReceiptModel, 100),
        ("write_off", SqlAlchemyStockWriteOffRepository, StockWriteOffModel, 200),
    ]:
        with session_factory() as session:
            repository = repository_type(session)
            original = repository.get(UUID(int=base))
            with pytest.raises(ConflictError, match="author"):
                repository.save(
                    replace(original, header=replace(original.header, author_id=uuid4()))
                )
            with pytest.raises(ConflictError, match="number"):
                repository.save(replace(original, header=replace(original.header, number="OTHER")))
            session.rollback()

            new = _new_document(kind, warehouses[0], products, unit_id, reason_id)
            with pytest.raises(ConflictError, match="DRAFT"):
                repository.save(
                    replace(new, header=replace(new.header, status=DocumentStatus.POSTED))
                )
            stolen = replace(original.lines[0], document_id=new.header.id)
            with pytest.raises(ConflictError, match="UUID"):
                repository.save(replace(new, lines=(stolen,)))
            for bad_line in [
                replace(new.lines[0], quantity=Decimal("1000000000000000")),
                replace(new.lines[0], quantity=Decimal("0.0000000001")),
                replace(new.lines[0], line_number=2**31),
            ]:
                with pytest.raises(ValidationError):
                    repository.save(replace(new, lines=(bad_line,)))
            if kind == "receipt":
                with pytest.raises(ValidationError, match="price"):
                    repository.save(
                        replace(new, lines=(replace(new.lines[0], price=Decimal("1e-10")),))
                    )
            session.rollback()

            # A failure after header INSERT must not leave a partially saved document.
            invalid = replace(new, lines=(new.lines[0], replace(new.lines[1], unit_id=uuid4())))
            with pytest.raises(IntegrityError):
                repository.save(invalid)
            session.rollback()
            assert repository.get(new.header.id) is None

            # Roll back header edits, line deletion, and a failing replacement together.
            original = repository.get(UUID(int=base))
            bad_replacement = replace(original.lines[1], id=uuid4(), unit_id=uuid4())
            with pytest.raises(IntegrityError):
                repository.save(
                    replace(
                        original,
                        header=replace(original.header, comment="Must roll back"),
                        lines=(original.lines[0], bad_replacement),
                    )
                )
            session.rollback()
            assert repository.get(original.header.id) == original

            # Another transaction may have posted a previously read draft.
            with session_factory() as other:
                other.execute(
                    update(model_type)
                    .where(model_type.id == str(original.header.id))
                    .values(status="POSTED")
                )
                other.commit()
            with pytest.raises(ConflictError, match="Unpost"):
                repository.save(replace(original, header=replace(original.header, comment="Stale")))
            session.rollback()
            stored = repository.get(original.header.id)
            assert stored.header.status is DocumentStatus.POSTED
            assert stored.header.comment == original.header.comment
