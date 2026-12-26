"""Real Application -> ports -> SQLAlchemy -> isolated MariaDB transactions."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from threading import Barrier, Event
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, func, select, update
from test_document_repositories import AUTHOR_ID, _queries, _seed
from test_document_service import actor

from warehouse_erp.catalog.infrastructure.models import ProductModel, UnitModel
from warehouse_erp.configuration.infrastructure.models import (
    AccountingSettingsModel,
    AdjustmentReasonModel,
)
from warehouse_erp.documents.application.commands import (
    ReceiptLineInput,
    SaveStockReceipt,
    SaveStockWriteOff,
    WriteOffLineInput,
)
from warehouse_erp.documents.application.service import DocumentsService
from warehouse_erp.documents.domain.repositories import DocumentFilters
from warehouse_erp.documents.infrastructure.models import (
    IssuedDocumentNumberModel,
    StockReceiptLineModel,
    StockReceiptModel,
)
from warehouse_erp.documents.infrastructure.unit_of_work import SqlAlchemyDocumentsUnitOfWork
from warehouse_erp.inventory.permissions import InventoryPermission as Permission
from warehouse_erp.shared.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from warehouse_erp.warehouse.infrastructure.models import WarehouseModel

NOW = datetime(2026, 10, 20, 12, tzinfo=UTC)


def operator(*permissions, warehouse=None):
    return replace(actor(*permissions, warehouse=warehouse), user_id=AUTHOR_ID)


def commands(warehouse, product, unit, reason):
    fields = dict(product_id=product, quantity=Decimal("1.25"), unit_id=unit, line_number=1)
    return [
        (
            "receipt",
            SaveStockReceipt(
                document_date=NOW,
                warehouse_id=warehouse,
                lines=(ReceiptLineInput(price=Decimal("3.2"), **fields),),
            ),
        ),
        (
            "write_off",
            SaveStockWriteOff(
                document_date=NOW,
                warehouse_id=warehouse,
                reason_id=reason,
                lines=(WriteOffLineInput(**fields),),
            ),
        ),
    ]


def service(session):
    return DocumentsService(SqlAlchemyDocumentsUnitOfWork(session))


def test_service_commits_both_types_scopes_lists_and_separates_create_from_edit(session_factory):
    with session_factory() as session:
        warehouses, products, unit, reason = _seed(session, NOW)
    creator = operator(Permission.CREATE_DOCUMENT, warehouse=warehouses[0])
    reader = operator(Permission.READ, warehouse=warehouses[0])
    editor = actor(Permission.EDIT_DOCUMENT, warehouse=warehouses[0])
    for kind, command in commands(warehouses[0], products[0], unit, reason):
        with session_factory() as session:
            app = service(session)
            create, edit = getattr(app, f"create_{kind}"), getattr(app, f"update_{kind}")
            get = getattr(app, f"get_{kind}")
            saved = create(command, creator)
            assert not session.in_transaction()
            assert saved.header.author_id == AUTHOR_ID
            assert saved.header.auto_number is not None and saved.header.number
            with session_factory() as observer:
                assert getattr(service(observer), f"get_{kind}")(command.id, reader) == saved
            assert create(command, creator) == saved  # Lost response; create-only is idempotent.
            with pytest.raises(ConflictError, match="different content"):
                create(replace(command, comment="Attempt to edit with create permission"), creator)
            assert get(command.id, reader) == saved
            changed = edit(
                replace(
                    command,
                    comment="Inventory",
                    lines=(replace(command.lines[0], quantity=Decimal("7.125")),),
                ),
                editor,
            )
            assert changed.header.author_id == saved.header.author_id
            assert changed.header.number == saved.header.number
            assert changed.header.auto_number == saved.header.auto_number
            assert changed.header.created_at == saved.header.created_at
            assert changed.lines[0].id == saved.lines[0].id
            assert changed.lines[0].created_at == saved.lines[0].created_at
            assert changed.lines[0].quantity == Decimal("7.125")
            list_documents = app.list_receipts if kind == "receipt" else app.list_write_offs
            with _queries(session.get_bind()) as queries:
                headers, total = list_documents(reader)
            assert total == len(headers) == 3  # Two seeded headers plus the new document.
            assert all(header.warehouse_id == warehouses[0] for header in headers)
            assert not any("_lines" in query for query in queries)
            assert list_documents(
                reader, filters=DocumentFilters(allowed_warehouse_ids=frozenset([warehouses[1]]))
            ) == ([], 0)
            with pytest.raises(ForbiddenError):
                get(command.id, operator(Permission.READ, warehouse=warehouses[1]))
            with pytest.raises(NotFoundError):
                edit(replace(command, id=uuid4()), editor)
            with pytest.raises(ConflictError, match="Unpost"):
                edit(replace(command, id=UUID(int=101 if kind == "receipt" else 201)), editor)

    # Refresh the locked old warehouse, even if the session has an older ORM copy.
    command = commands(warehouses[0], products[0], unit, reason)[0][1]
    with session_factory() as session:
        saved = service(session).create_receipt(command, creator)
    with session_factory() as stale:
        stale_model = stale.get(StockReceiptModel, str(saved.header.id))
        assert stale_model.warehouse_id == str(warehouses[0])
        with session_factory() as other:
            moved = service(other).update_receipt(
                replace(command, warehouse_id=warehouses[1]), operator(Permission.EDIT_DOCUMENT)
            )
        with pytest.raises(ForbiddenError):
            service(stale).update_receipt(command, editor)
        with session_factory() as observer:
            assert service(observer).get_receipt(command.id, operator(Permission.READ)) == moved


def test_service_reads_current_references_and_rolls_back_entire_failed_saves(session_factory):
    with session_factory() as session:
        warehouses, products, unit, reason = _seed(session, NOW)
    user = operator(Permission.CREATE_DOCUMENT)
    command = commands(warehouses[0], products[0], unit, reason)[0][1]
    with session_factory() as stale:
        product = stale.get(ProductModel, str(products[0]))
        assert product.active
        with session_factory.begin() as other:
            other.execute(
                update(ProductModel).where(ProductModel.id == str(products[0])).values(active=False)
            )
        with pytest.raises(ValidationError, match="Product is inactive"):
            service(stale).create_receipt(command, user)
        assert not stale.in_transaction()
    with session_factory.begin() as session:
        session.execute(
            update(ProductModel).where(ProductModel.id == str(products[0])).values(active=True)
        )
    for model, item_id, fields, message in [
        (WarehouseModel, warehouses[0], {"active": False}, "Warehouse is inactive"),
        (WarehouseModel, warehouses[0], {"address_storage_enabled": True}, "Address-based"),
        (UnitModel, unit, {"active": False}, "Unit is inactive"),
    ]:
        with session_factory.begin() as session:
            session.execute(update(model).where(model.id == str(item_id)).values(**fields))
        with session_factory() as session:
            with pytest.raises(ValidationError, match=message):
                service(session).create_receipt(command, user)
        with session_factory.begin() as session:
            session.execute(
                update(model)
                .where(model.id == str(item_id))
                .values(**{key: not value for key, value in fields.items()})
            )
    with session_factory.begin() as session:
        session.execute(
            update(AdjustmentReasonModel)
            .where(AdjustmentReasonModel.id == str(reason))
            .values(active=False)
        )
    with session_factory() as session:
        write_off = commands(warehouses[0], products[0], unit, reason)[1][1]
        with pytest.raises(ValidationError, match="reason is inactive"):
            service(session).create_write_off(write_off, user)
        with pytest.raises(NotFoundError, match="reason not found"):
            service(session).create_write_off(replace(write_off, reason_id=uuid4()), user)
        with pytest.raises(NotFoundError, match="Warehouse not found"):
            service(session).create_receipt(replace(command, warehouse_id=uuid4()), user)
        with pytest.raises(NotFoundError, match="Product not found"):
            service(session).create_receipt(
                replace(command, lines=(replace(command.lines[0], product_id=uuid4()),)), user
            )
        with pytest.raises(NotFoundError, match="Unit not found"):
            service(session).create_receipt(
                replace(command, lines=(replace(command.lines[0], unit_id=uuid4()),)), user
            )
        # A foreign line UUID fails after the new header/number have already been flushed.
        foreign = session.scalar(select(StockReceiptLineModel.id).limit(1))
        with pytest.raises(ConflictError, match="another document"):
            service(session).create_receipt(
                replace(command, lines=(replace(command.lines[0], id=UUID(foreign)),)), user
            )
        assert session.get(StockReceiptModel, str(command.id)) is None
        session.rollback()
        # A vanished authenticated author is still protected by the database FK.
        with pytest.raises(ConflictError, match="identifiers or references"):
            service(session).create_receipt(command, actor(Permission.CREATE_DOCUMENT))

        def reject_commit(session):
            raise RuntimeError("Commit rejected")

        event.listen(session, "before_commit", reject_commit, once=True)
        with pytest.raises(RuntimeError, match="Commit rejected"):
            service(session).create_receipt(command, user)
    with session_factory() as observer:
        assert observer.get(StockReceiptModel, str(command.id)) is None
        assert observer.scalar(select(func.count()).select_from(IssuedDocumentNumberModel)) == 0


def test_service_date_lock_uses_timezone_and_checks_old_and_new_dates(session_factory):
    with session_factory() as session:
        warehouses, products, unit, reason = _seed(session, NOW)
    for kind, command in commands(warehouses[0], products[0], unit, reason):
        with session_factory() as session:
            app = service(session)
            creator = getattr(app, f"create_{kind}")
            editor = getattr(app, f"update_{kind}")
            saved = creator(command, operator(Permission.CREATE_DOCUMENT))
            with session_factory.begin() as other:
                other.execute(
                    update(AccountingSettingsModel).values(
                        accounting_timezone="America/New_York",
                        changes_locked_through=date(2026, 10, 20),
                    )
                )
            with pytest.raises(ValidationError, match="locked period"):
                creator(
                    replace(
                        command, id=uuid4(), document_date=datetime(2026, 10, 21, 0, 30, tzinfo=UTC)
                    ),
                    operator(Permission.CREATE_DOCUMENT),
                )
            open_date = datetime(2026, 10, 21, 12, tzinfo=UTC)
            with pytest.raises(ValidationError, match="locked period"):
                editor(
                    replace(command, document_date=open_date), operator(Permission.EDIT_DOCUMENT)
                )
            open_command = replace(
                command,
                id=uuid4(),
                document_date=open_date,
                lines=tuple(replace(line, id=uuid4()) for line in command.lines),
            )
            opened = creator(open_command, operator(Permission.CREATE_DOCUMENT))
            with pytest.raises(ValidationError, match="locked period"):
                editor(
                    replace(open_command, document_date=command.document_date),
                    operator(Permission.EDIT_DOCUMENT),
                )
            assert getattr(app, f"get_{kind}")(command.id, operator(Permission.READ)) == saved
            assert (
                getattr(app, f"get_{kind}")(opened.header.id, operator(Permission.READ)) == opened
            )
            session.rollback()
            with session_factory.begin() as other:
                other.execute(update(AccountingSettingsModel).values(changes_locked_through=None))


def test_concurrent_application_creates_and_same_uuid_retry(session_factory):
    with session_factory() as session:
        warehouses, products, unit, reason = _seed(session, NOW)
    user = operator(Permission.CREATE_DOCUMENT)
    inputs = [item for _ in range(2) for item in commands(warehouses[0], products[0], unit, reason)]
    gate = Barrier(4)

    def create(kind, command, barrier):
        barrier.wait(timeout=20)
        with session_factory() as session:
            return kind, getattr(service(session), f"create_{kind}")(command, user)

    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(create, kind, command, gate) for kind, command in inputs]
        results = [future.result(timeout=60) for future in futures]
    for kind in ["receipt", "write_off"]:
        assert len({doc.header.auto_number for name, doc in results if name == kind}) == 2
    gate = Barrier(2)
    command = commands(warehouses[0], products[0], unit, reason)[0][1]
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(create, "receipt", command, gate) for _ in range(2)]
        receipts = [future.result(timeout=60)[1] for future in futures]
    assert receipts[0] == receipts[1]
    # Different create payloads with the same UUID must not turn into a silent edit.
    gate = Barrier(2)
    race = commands(warehouses[0], products[0], unit, reason)[0][1]

    def conflicting_create(comment):
        try:
            return create("receipt", replace(race, comment=comment), gate)[1]
        except ConflictError:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(conflicting_create, ["first", "second"]))
    assert sum(result is not None for result in results) == 1

    # Compatible shared policy/reference locks must allow another document to
    # commit while the first service is paused immediately before its commit.
    entered, release = Event(), Event()
    holding = commands(warehouses[0], products[0], unit, reason)[0][1]
    independent = commands(warehouses[0], products[0], unit, reason)[0][1]

    def held_create():
        with session_factory() as session:

            def wait_for_release(session):
                entered.set()
                if not release.wait(timeout=30):
                    raise RuntimeError("Second creation did not complete independently")

            event.listen(session, "before_commit", wait_for_release, once=True)
            return service(session).create_receipt(holding, user)

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(held_create)
        try:
            assert entered.wait(timeout=20)
            second = executor.submit(create, "receipt", independent, Barrier(1))
            assert second.result(timeout=15)[1].header.id == independent.id
            assert not first.done()
        finally:
            release.set()
        assert first.result(timeout=30).header.id == holding.id
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(IssuedDocumentNumberModel)) == 8
