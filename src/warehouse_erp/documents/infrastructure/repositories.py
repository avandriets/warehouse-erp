"""Document repositories: public save, list, count, and get operations."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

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
from warehouse_erp.documents.infrastructure.mapping import (
    line_fields,
    to_receipt_header,
    to_write_off_header,
)
from warehouse_erp.documents.infrastructure.models import (
    StockReceiptLineModel,
    StockReceiptModel,
    StockWriteOffLineModel,
    StockWriteOffModel,
)
from warehouse_erp.documents.infrastructure.persistence import save_document
from warehouse_erp.documents.infrastructure.queries import (
    filtered_query,
    load_document,
    validate_page,
)


class SqlAlchemyStockReceiptRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(self, document: StockReceiptDocument) -> None:
        save_document(
            self.session, document, StockReceiptModel, StockReceiptLineModel, create_only=True
        )

    def get_header_for_update(self, document_id: UUID) -> StockReceiptHeader | None:
        model = self.session.scalar(
            select(StockReceiptModel)
            .where(StockReceiptModel.id == str(document_id))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return None if model is None else to_receipt_header(model)

    def save(self, document: StockReceiptDocument) -> None:
        save_document(self.session, document, StockReceiptModel, StockReceiptLineModel)

    def list_headers(
        self,
        *,
        filters: DocumentFilters | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[StockReceiptHeader]:
        validate_page(limit, offset)
        statement = filtered_query(StockReceiptModel, filters).order_by(
            StockReceiptModel.document_date.desc(),
            StockReceiptModel.id.desc(),
        )
        return [
            to_receipt_header(row)
            for row in self.session.scalars(statement.limit(limit).offset(offset))
        ]

    def count_headers(self, *, filters: DocumentFilters | None = None) -> int:
        query = filtered_query(StockReceiptModel, filters)
        return self.session.scalar(select(func.count()).select_from(query.subquery())) or 0

    def get(self, document_id: UUID) -> StockReceiptDocument | None:
        model = load_document(self.session, StockReceiptModel, StockReceiptLineModel, document_id)
        if model is None:
            return None
        return StockReceiptDocument(
            header=to_receipt_header(model),
            lines=tuple(
                StockReceiptLine(price=line.price, **line_fields(line, line.document_id))
                for line in model.lines
            ),
        )


class SqlAlchemyStockWriteOffRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(self, document: StockWriteOffDocument) -> None:
        save_document(
            self.session, document, StockWriteOffModel, StockWriteOffLineModel, create_only=True
        )

    def get_header_for_update(self, document_id: UUID) -> StockWriteOffHeader | None:
        model = self.session.scalar(
            select(StockWriteOffModel)
            .where(StockWriteOffModel.id == str(document_id))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return None if model is None else to_write_off_header(model)

    def save(self, document: StockWriteOffDocument) -> None:
        save_document(self.session, document, StockWriteOffModel, StockWriteOffLineModel)

    def list_headers(
        self,
        *,
        filters: DocumentFilters | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[StockWriteOffHeader]:
        validate_page(limit, offset)
        statement = filtered_query(StockWriteOffModel, filters).order_by(
            StockWriteOffModel.document_date.desc(),
            StockWriteOffModel.id.desc(),
        )
        return [
            to_write_off_header(row)
            for row in self.session.scalars(statement.limit(limit).offset(offset))
        ]

    def count_headers(self, *, filters: DocumentFilters | None = None) -> int:
        query = filtered_query(StockWriteOffModel, filters)
        return self.session.scalar(select(func.count()).select_from(query.subquery())) or 0

    def get(self, document_id: UUID) -> StockWriteOffDocument | None:
        model = load_document(self.session, StockWriteOffModel, StockWriteOffLineModel, document_id)
        if model is None:
            return None
        return StockWriteOffDocument(
            header=to_write_off_header(model),
            lines=tuple(
                StockWriteOffLine(**line_fields(line, line.document_id)) for line in model.lines
            ),
        )
