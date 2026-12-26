"""MariaDB sequences and immutable display numbers; no annual counters."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.mysql import insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from warehouse_erp.configuration.domain.entities import DocumentType
from warehouse_erp.configuration.infrastructure.models import (
    ConfigurationGuardModel,
    DocumentNumberingModel,
)
from warehouse_erp.documents.domain.numbering import DocumentNumberingPolicy
from warehouse_erp.documents.domain.stock_receipt import StockReceiptDocument
from warehouse_erp.documents.domain.stock_write_off import StockWriteOffDocument
from warehouse_erp.documents.infrastructure.mapping import to_database_datetime
from warehouse_erp.documents.infrastructure.models import (
    STOCK_RECEIPT_SEQUENCE,
    STOCK_WRITE_OFF_SEQUENCE,
    IssuedDocumentNumberModel,
    StockReceiptModel,
    StockWriteOffModel,
)
from warehouse_erp.shared.errors import ConflictError, ValidationError


def prepare_header(
    session: Session,
    document: StockReceiptDocument | StockWriteOffDocument,
    header_model: type[StockReceiptModel] | type[StockWriteOffModel],
    now: datetime,
) -> tuple[StockReceiptModel | StockWriteOffModel, bool]:
    """Lock an existing header or insert one without locking a missing-key gap.

    ON DUPLICATE KEY handles simultaneous first saves of the same UUID. Losing
    attempts consume a sequence value (allowed) and then use the winning header.
    """
    document_id = str(document.header.id)
    exists = session.scalar(select(header_model.id).where(header_model.id == document_id))
    if exists is not None:
        model = session.scalar(
            select(header_model)
            .where(header_model.id == document_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if model is None:
            raise ConflictError("Document was deleted during saving")
        return model, False
    if document.header.number is not None or document.header.auto_number is not None:
        # A caller may already know a number committed after its older snapshot.
        model = session.scalar(
            select(header_model)
            .where(header_model.id == document_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if model is not None:
            return model, False
        raise ValidationError("New document numbers are assigned automatically")

    # Compatible shared locks let all creators proceed together. Settings writers
    # take the exclusive counterpart, so a format cannot change halfway through.
    guard = session.scalar(
        select(ConfigurationGuardModel)
        .where(ConfigurationGuardModel.id == 1)
        .with_for_update(read=True)
    )
    if guard is None:
        raise RuntimeError("Configuration must be migrated before saving documents")
    kind = (
        DocumentType.STOCK_RECEIPT
        if header_model is StockReceiptModel
        else DocumentType.STOCK_WRITE_OFF
    )
    old = session.scalar(
        select(IssuedDocumentNumberModel.document_id).where(
            IssuedDocumentNumberModel.document_type == kind.value,
            IssuedDocumentNumberModel.document_id == document_id,
        )
    )
    if old is not None:
        # A concurrent creation may have committed after our first snapshot.
        model = session.scalar(
            select(header_model)
            .where(header_model.id == document_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if model is None:
            raise ConflictError("A deleted document identity cannot be reused")
        return model, False
    rule = session.scalar(
        select(DocumentNumberingModel)
        .where(DocumentNumberingModel.document_type == kind.value)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    )
    if rule is None:
        raise RuntimeError("Document numbering settings must be migrated")
    policy = DocumentNumberingPolicy(prefix=rule.prefix, numeric_width=rule.numeric_width)
    sequence = (
        STOCK_RECEIPT_SEQUENCE if header_model is StockReceiptModel else STOCK_WRITE_OFF_SEQUENCE
    )
    while True:
        try:
            auto_number = session.scalar(sequence.next_value())
        except OperationalError as exc:
            if exc.orig.args[0] == 4084:
                raise ValidationError("Document number sequence is exhausted") from exc
            raise
        number = policy.format(auto_number)
        reserved = session.scalar(
            select(IssuedDocumentNumberModel.number).where(
                IssuedDocumentNumberModel.document_type == kind.value,
                IssuedDocumentNumberModel.number == number,
            )
        )
        occupied = session.scalar(select(header_model.id).where(header_model.number == number))
        if reserved is not None or occupied is not None:
            continue
        values = dict(
            id=document_id,
            document_date=to_database_datetime(document.header.document_date),
            auto_number=auto_number,
            number=number,
            author_id=str(document.header.author_id),
            warehouse_id=str(document.header.warehouse_id),
            comment=document.header.comment,
            status="DRAFT",
            created_at=now,
            updated_at=now,
        )
        if isinstance(document, StockWriteOffDocument):
            values["reason_id"] = str(document.header.reason_id)
        statement = insert(header_model).values(**values)
        session.execute(statement.on_duplicate_key_update(id=header_model.id))
        model = session.scalar(
            select(header_model)
            .where(header_model.id == document_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if model is None:
            # An old display number collided under the database's collation.
            continue
        is_new = model.auto_number == auto_number
        if is_new:
            session.add(
                IssuedDocumentNumberModel(
                    document_type=kind.value,
                    document_id=document_id,
                    auto_number=auto_number,
                    number=number,
                    assigned_at=now,
                )
            )
            session.flush()
        return model, is_new
