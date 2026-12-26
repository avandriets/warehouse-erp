"""Conversions between persisted values and domain document objects."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from warehouse_erp.documents.domain.base import DocumentStatus
from warehouse_erp.documents.domain.stock_receipt import StockReceiptHeader
from warehouse_erp.documents.domain.stock_write_off import StockWriteOffHeader
from warehouse_erp.documents.infrastructure.models import (
    DocumentHeaderColumns,
    DocumentLineColumns,
    StockReceiptModel,
    StockWriteOffModel,
)


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def to_database_datetime(value: datetime) -> datetime:
    return as_utc(value).replace(tzinfo=None, microsecond=0)


def _header_fields(model: DocumentHeaderColumns) -> dict[str, Any]:
    return dict(
        id=UUID(model.id),
        document_date=as_utc(model.document_date),
        auto_number=model.auto_number,
        number=model.number,
        author_id=UUID(model.author_id),
        warehouse_id=UUID(model.warehouse_id),
        comment=model.comment,
        status=DocumentStatus(model.status),
        created_at=as_utc(model.created_at),
        updated_at=as_utc(model.updated_at),
    )


def line_fields(model: DocumentLineColumns, document_id: str) -> dict[str, Any]:
    return dict(
        id=UUID(model.id),
        document_id=UUID(document_id),
        product_id=UUID(model.product_id),
        quantity=model.quantity,
        unit_id=UUID(model.unit_id),
        line_number=model.line_number,
        created_at=as_utc(model.created_at),
        updated_at=as_utc(model.updated_at),
    )


def to_receipt_header(model: StockReceiptModel) -> StockReceiptHeader:
    return StockReceiptHeader(**_header_fields(model))


def to_write_off_header(model: StockWriteOffModel) -> StockWriteOffHeader:
    return StockWriteOffHeader(reason_id=UUID(model.reason_id), **_header_fields(model))
