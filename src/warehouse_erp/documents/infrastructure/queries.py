"""Document loading, shared header filters and pagination validation."""

from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.attributes import set_committed_value

from warehouse_erp.documents.domain.base import DocumentStatus
from warehouse_erp.documents.domain.repositories import DocumentFilters
from warehouse_erp.documents.infrastructure.mapping import as_utc
from warehouse_erp.documents.infrastructure.models import (
    StockReceiptLineModel,
    StockReceiptModel,
    StockWriteOffLineModel,
    StockWriteOffModel,
)
from warehouse_erp.documents.infrastructure.persistence import saved_in_current_transaction
from warehouse_erp.shared.errors import ValidationError


def filtered_query[Model: (StockReceiptModel, StockWriteOffModel)](
    model: type[Model],
    filters: DocumentFilters | None,
) -> Select[tuple[Model]]:
    statement = select(model)
    if filters is None:
        return statement
    if (
        filters.date_from
        and filters.date_to
        and as_utc(filters.date_from) > as_utc(filters.date_to)
    ):
        raise ValidationError("date_from must not be later than date_to")
    if filters.warehouse_id is not None:
        statement = statement.where(model.warehouse_id == str(filters.warehouse_id))
    if filters.allowed_warehouse_ids is not None:
        statement = statement.where(
            model.warehouse_id.in_([str(item) for item in filters.allowed_warehouse_ids])
        )
    if filters.status is not None:
        if not isinstance(filters.status, DocumentStatus):
            raise ValidationError("status must be a DocumentStatus")
        statement = statement.where(model.status == filters.status.value)
    if filters.date_from is not None:
        statement = statement.where(
            model.document_date >= as_utc(filters.date_from).replace(tzinfo=None)
        )
    if filters.date_to is not None:
        statement = statement.where(
            model.document_date <= as_utc(filters.date_to).replace(tzinfo=None)
        )
    if filters.q and filters.q.strip():
        statement = statement.where(model.number.contains(filters.q.strip(), autoescape=True))
    return statement


def validate_page(limit: int, offset: int) -> None:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValidationError("limit must be an integer between 1 and 100")
    if type(offset) is not int or offset < 0:
        raise ValidationError("offset must be a nonnegative integer")


def load_document[Model: (StockReceiptModel, StockWriteOffModel)](
    session: Session,
    model_type: type[Model],
    line_type: type[StockReceiptLineModel] | type[StockWriteOffLineModel],
    document_id: UUID,
) -> Model | None:
    key = str(document_id)
    if saved_in_current_transaction(session, model_type, key):
        # A same-UUID creation can be won by another transaction after our initial
        # REPEATABLE READ snapshot. Current reads return the header/lines we locked
        # while saving, rather than that older snapshot. Ordinary GETs stay unlocked.
        model = session.scalar(
            select(model_type).where(model_type.id == key).with_for_update(read=True)
        )
        if model is not None:
            lines = list(
                session.scalars(
                    select(line_type)
                    .where(line_type.document_id == key)
                    .order_by(line_type.line_number)
                    .with_for_update(read=True)
                )
            )
            set_committed_value(model, "lines", lines)
        return model
    return session.scalar(
        select(model_type).where(model_type.id == key).options(selectinload(model_type.lines))
    )
