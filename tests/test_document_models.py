from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, insert, select
from sqlalchemy.exc import IntegrityError, InvalidRequestError, OperationalError
from sqlalchemy.orm import selectinload

from warehouse_erp.catalog.infrastructure.models import CategoryModel, ProductModel, UnitModel
from warehouse_erp.configuration.infrastructure.models import AdjustmentReasonModel
from warehouse_erp.documents.infrastructure.models import (
    StockReceiptLineModel,
    StockReceiptModel,
    StockWriteOffLineModel,
    StockWriteOffModel,
)
from warehouse_erp.warehouse.infrastructure.models import WarehouseModel

AUTHOR_ID = "00000000-0000-0000-0000-000000000001"


@contextmanager
def _constraint_error(session):
    # MariaDB reports CHECK violations as OperationalError (4025), unlike FK/UNIQUE.
    with pytest.raises((IntegrityError, OperationalError)) as failure, session.begin_nested():
        yield
    assert failure.value.orig.args[0] in {1048, 1062, 1451, 1452, 4025}


def _references(session, now):
    category_id, unit_id, warehouse_id, reason_id = (str(uuid4()) for _ in range(4))
    dates = dict(created_at=now, updated_at=now)
    session.add_all(
        [
            CategoryModel(id=category_id, code="DOC", name="Documents", active=True, **dates),
            UnitModel(
                id=unit_id,
                code="DOC_KG",
                name="Kilogram",
                symbol="kg",
                dimension="MASS",
                precision=6,
                active=True,
                **dates,
            ),
            WarehouseModel(
                id=warehouse_id,
                code="DOC",
                name="Warehouse",
                active=True,
                created_by=AUTHOR_ID,
                updated_by=AUTHOR_ID,
                **dates,
            ),
            AdjustmentReasonModel(
                id=reason_id,
                code="SHORTAGE",
                name="Inventory shortage",
                active=True,
                operation="WRITE_OFF",
                **dates,
            ),
        ]
    )
    session.flush()
    products = [str(uuid4()), str(uuid4())]
    for index, product_id in enumerate(products):
        session.add(
            ProductModel(
                id=product_id,
                code=f"DOC_{index}",
                name=f"Product {index}",
                category_id=category_id,
                storage_unit_id=unit_id,
                active=True,
                **dates,
            )
        )
    session.flush()
    return unit_id, warehouse_id, reason_id, products


def test_document_tables_support_atomic_saves_relationships_and_constraints(session_factory):
    now = datetime.now(UTC).replace(microsecond=0)
    receipt_id, write_off_id = str(uuid4()), str(uuid4())
    dates = dict(created_at=now, updated_at=now)
    with session_factory() as session:
        unit_id, warehouse_id, reason_id, products = _references(session, now)
        header = dict(
            number="FIXTURE",
            document_date=now,
            author_id=AUTHOR_ID,
            warehouse_id=warehouse_id,
            **dates,
        )
        session.add_all(
            [
                StockReceiptModel(id=receipt_id, comment="Opening balance", **header),
                StockWriteOffModel(id=write_off_id, reason_id=reason_id, **header),
            ]
        )
        session.flush()  # Header INSERTs remain in the transaction containing the lines.
        assert session.get(StockReceiptModel, receipt_id).status == "DRAFT"

        receipt_line = dict(
            document_id=receipt_id,
            product_id=products[0],
            unit_id=unit_id,
            line_number=1,
            quantity=Decimal("0.123456789"),
            price=Decimal("1.000000001"),
            **dates,
        )
        first_id = str(uuid4())
        session.add_all(
            [
                StockReceiptLineModel(
                    id=str(uuid4()),
                    **{
                        **receipt_line,
                        "product_id": products[1],
                        "line_number": 2,
                    },
                ),
                StockReceiptLineModel(id=first_id, **receipt_line),
                StockWriteOffLineModel(
                    id=str(uuid4()),
                    document_id=write_off_id,
                    product_id=products[0],
                    unit_id=unit_id,
                    line_number=1,
                    quantity=Decimal("0.01"),
                    **dates,
                ),
            ]
        )
        session.commit()  # Commit complete documents: headers and lines together.

    with session_factory() as session:
        receipt = session.scalar(
            select(StockReceiptModel).where(StockReceiptModel.id == receipt_id)
        )
        with pytest.raises(InvalidRequestError, match="lazy='raise'"):
            _ = receipt.lines
        receipt = session.scalar(
            select(StockReceiptModel)
            .where(StockReceiptModel.id == receipt_id)
            .options(selectinload(StockReceiptModel.lines))
        )
        assert [line.line_number for line in receipt.lines] == [1, 2]
        assert receipt.lines[0].amount == Decimal("0.123456789123456789")
        assert receipt.lines[0].created_at == now.replace(tzinfo=None)
        assert receipt.lines[0].document_id == receipt.id
        write_off = session.scalar(
            select(StockWriteOffModel)
            .where(StockWriteOffModel.id == write_off_id)
            .options(selectinload(StockWriteOffModel.lines))
        )
        assert write_off.reason_id == reason_id
        assert write_off.lines[0].quantity == Decimal("0.01")
        assert "price" not in StockWriteOffLineModel.__table__.columns

        # A third Product and a free line number isolate each DB constraint.
        third_id = str(uuid4())
        session.add(
            ProductModel(
                id=third_id,
                code="DOC_3",
                name="Third",
                storage_unit_id=unit_id,
                category_id=session.get(ProductModel, products[0]).category_id,
                active=True,
                **dates,
            )
        )
        session.flush()
        candidate = {**receipt_line, "product_id": third_id, "line_number": 3}
        # Check DB protection even when inserts bypass the domain objects.
        for changes in [
            {"quantity": Decimal("0")},
            {"quantity": Decimal("-1")},
            {"price": Decimal("-1")},
            {"line_number": 0},
            {"document_id": str(uuid4())},
            {"product_id": str(uuid4())},
            {"unit_id": str(uuid4())},
            {"product_id": products[0]},  # Duplicate product alone.
            {"line_number": 1},  # Duplicate line number alone.
        ]:
            with _constraint_error(session):
                session.execute(
                    insert(StockReceiptLineModel).values(
                        **{**candidate, "id": str(uuid4()), **changes}
                    )
                )
        for changes in [
            {"auto_number": None},
            {"auto_number": session.get(StockWriteOffModel, write_off_id).auto_number},
            {"number": None},
            {"number": "FIXTURE"},
            {"reason_id": None},
            {"reason_id": str(uuid4())},
            {"status": "UNKNOWN"},
            {"author_id": str(uuid4())},
            {"warehouse_id": str(uuid4())},
        ]:
            with _constraint_error(session):
                session.execute(
                    insert(StockWriteOffModel).values(
                        **{
                            **header,
                            "id": str(uuid4()),
                            "number": str(uuid4()),
                            "reason_id": reason_id,
                            **changes,
                        }
                    )
                )
        write_off_line = dict(
            id=str(uuid4()),
            document_id=write_off_id,
            product_id=third_id,
            unit_id=unit_id,
            line_number=2,
            quantity=Decimal("1"),
            **dates,
        )
        for changes in [
            {"quantity": 0},
            {"line_number": 0},
            {"document_id": str(uuid4())},
            {"product_id": products[0]},
            {"line_number": 1},
        ]:
            with _constraint_error(session):
                session.execute(
                    insert(StockWriteOffLineModel).values(**{**write_off_line, **changes})
                )
        with _constraint_error(session):
            session.execute(delete(StockReceiptModel).where(StockReceiptModel.id == receipt_id))
        with _constraint_error(session):
            session.execute(
                delete(AdjustmentReasonModel).where(AdjustmentReasonModel.id == reason_id)
            )

        line = session.get(StockReceiptLineModel, first_id)
        line.quantity = Decimal("2")
        session.flush()
        session.refresh(line)
        assert line.amount == Decimal("2.000000002")
        assert line.created_at == now.replace(tzinfo=None)
        line.quantity = Decimal("999999999999999.999999999")
        line.price = Decimal("999999999999999.999999999")
        session.flush()
        session.refresh(line)
        assert line.amount == Decimal("999999999999999999999998000000.000000000000000001")
        changed_at = now + timedelta(seconds=1)
        line.updated_at = changed_at
        receipt.updated_at = changed_at
        session.commit()
        session.refresh(receipt)
        session.refresh(line)
        assert receipt.updated_at == line.updated_at == changed_at.replace(tzinfo=None)
        assert receipt.created_at == line.created_at == now.replace(tzinfo=None)
