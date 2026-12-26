"""Save an entire draft within the caller's SQLAlchemy transaction."""

from fractions import Fraction
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from warehouse_erp.documents.domain.base import DocumentStatus, utc_now
from warehouse_erp.documents.domain.stock_receipt import StockReceiptDocument, StockReceiptLine
from warehouse_erp.documents.domain.stock_write_off import StockWriteOffDocument, StockWriteOffLine
from warehouse_erp.documents.infrastructure.mapping import to_database_datetime
from warehouse_erp.documents.infrastructure.models import (
    StockReceiptLineModel,
    StockReceiptModel,
    StockWriteOffLineModel,
    StockWriteOffModel,
)
from warehouse_erp.documents.infrastructure.numbering import prepare_header
from warehouse_erp.shared.errors import ConflictError, ValidationError


def _line_values(line: StockReceiptLine | StockWriteOffLine) -> dict[str, Any]:
    values = dict(
        product_id=str(line.product_id),
        quantity=line.quantity,
        unit_id=str(line.unit_id),
        line_number=line.line_number,
    )
    if isinstance(line, StockReceiptLine):
        values["price"] = line.price
    return values


def _validate_storage(document: StockReceiptDocument | StockWriteOffDocument) -> None:
    if document.header.status is not DocumentStatus.DRAFT:
        raise ConflictError("Only DRAFT documents can be saved; posting is a separate operation")
    if document.header.number is not None and len(document.header.number) > 64:
        raise ValidationError("Document number must not exceed 64 characters")
    for line in document.lines:
        if line.line_number > 2**31 - 1:
            raise ValidationError("line_number exceeds storage range")
        values = {"quantity": line.quantity}
        if isinstance(line, StockReceiptLine):
            values["price"] = line.price
        for name, value in values.items():
            if value >= 10**15 or (Fraction(value) * 10**9).denominator != 1:
                raise ValidationError(
                    f"{name} must be less than 10^15 with at most 9 decimal places"
                )


def saved_in_current_transaction(session: Session, model: type, document_id: str) -> bool:
    transaction, keys = session.info.get("saved_documents", (None, set()))
    return transaction is session.get_transaction() and (model, document_id) in keys


def _remember_save(session: Session, model: type, document_id: str) -> None:
    transaction = session.get_transaction()
    previous, keys = session.info.get("saved_documents", (None, set()))
    if previous is not transaction:
        keys = set()
    keys.add((model, document_id))
    session.info["saved_documents"] = (transaction, keys)


def save_document(
    session: Session,
    document: StockReceiptDocument | StockWriteOffDocument,
    header_model: type[StockReceiptModel] | type[StockWriteOffModel],
    line_model: type[StockReceiptLineModel] | type[StockWriteOffLineModel],
    *,
    create_only: bool = False,
) -> None:
    """Flush within the caller's transaction; the caller must roll back on any failure."""
    _validate_storage(document)
    document_id = str(document.header.id)
    incoming = {str(line.id): line for line in document.lines}
    now = to_database_datetime(utc_now())
    # Lock and refresh the stored state, even if this session previously read an old draft.
    with session.no_autoflush:
        model, is_new = prepare_header(session, document, header_model, now)
        if model.status != DocumentStatus.DRAFT.value:
            raise ConflictError("Unpost the document before saving changes")
        if model.author_id != str(document.header.author_id):
            raise ConflictError("The original document author cannot be changed")
        if document.header.number is not None and model.number != document.header.number:
            raise ConflictError("An assigned document number cannot be changed")
        if (
            document.header.auto_number is not None
            and model.auto_number != document.header.auto_number
        ):
            raise ConflictError("An assigned auto_number cannot be changed")
        rows = (
            list(
                session.scalars(
                    select(line_model)
                    .where(line_model.document_id == document_id)
                    .order_by(line_model.id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            )
            if not is_new
            else []
        )
        existing = {row.id: row for row in rows}
        added_ids = incoming.keys() - existing.keys()
        if (
            added_ids
            and session.scalar(select(line_model.id).where(line_model.id.in_(added_ids)).limit(1))
            is not None
        ):
            raise ConflictError("Line UUID already belongs to another document")

    values = dict(
        document_date=to_database_datetime(document.header.document_date),
        number=model.number,
        warehouse_id=str(document.header.warehouse_id),
        comment=document.header.comment,
    )
    if isinstance(document, StockWriteOffDocument):
        values["reason_id"] = str(document.header.reason_id)
    header_changed = is_new or any(getattr(model, key) != value for key, value in values.items())
    changed_ids = {
        line_id
        for line_id in incoming.keys() & existing.keys()
        if any(
            getattr(existing[line_id], key) != value
            for key, value in _line_values(incoming[line_id]).items()
        )
    }
    removed_ids = existing.keys() - incoming.keys()
    if create_only and not is_new and (header_changed or changed_ids or added_ids or removed_ids):
        raise ConflictError("Document UUID already exists with different content; use update")
    if not header_changed and not changed_ids and not added_ids and not removed_ids:
        _remember_save(session, header_model, document_id)
        return
    if not is_new:
        for key, value in values.items():
            setattr(model, key, value)
        model.updated_at = now

    # Product swaps cannot be updated in-place under an immediate UNIQUE constraint.
    # Replace only those changed draft rows, retaining their UUID and creation timestamp.
    replaced_ids = {
        line_id
        for line_id in changed_ids
        if existing[line_id].product_id != str(incoming[line_id].product_id)
    }
    for line_id in removed_ids | replaced_ids:
        session.delete(existing[line_id])
    session.flush()

    # Move renumbered rows to free positive numbers before assigning the final numbers.
    # This permits swaps without violating UNIQUE(document_id, line_number).
    reserved = {row.line_number for row in rows} | {line.line_number for line in document.lines}
    temporary = 1
    for line_id in sorted(changed_ids - replaced_ids):
        row = existing[line_id]
        if row.line_number != incoming[line_id].line_number:
            while temporary in reserved:
                temporary += 1
            row.line_number = temporary
            reserved.add(temporary)
    session.flush()

    for line_id, line in incoming.items():
        if line_id in added_ids or line_id in replaced_ids:
            session.add(
                line_model(
                    id=line_id,
                    document_id=document_id,
                    created_at=existing[line_id].created_at if line_id in replaced_ids else now,
                    updated_at=now,
                    **_line_values(line),
                )
            )
        elif line_id in changed_ids:
            row = existing[line_id]
            for key, value in _line_values(line).items():
                setattr(row, key, value)
            row.updated_at = now
    session.flush()
    session.expire(model, ["lines"])
    _remember_save(session, header_model, document_id)
