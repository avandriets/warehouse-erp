from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from warehouse_erp.documents.domain.base import DocumentStatus
from warehouse_erp.documents.domain.stock_receipt import StockReceiptDocument, StockReceiptHeader
from warehouse_erp.documents.domain.stock_write_off import (
    StockWriteOffDocument,
    StockWriteOffHeader,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class DocumentFilters:
    warehouse_id: UUID | None = None
    allowed_warehouse_ids: frozenset[UUID] | None = None
    status: DocumentStatus | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    q: str | None = None


class StockReceiptRepository(Protocol):
    def create(self, document: StockReceiptDocument) -> None: ...

    def get_header_for_update(self, document_id: UUID) -> StockReceiptHeader | None: ...

    def save(self, document: StockReceiptDocument) -> None: ...

    def list_headers(
        self,
        *,
        filters: DocumentFilters | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[StockReceiptHeader]: ...

    def count_headers(self, *, filters: DocumentFilters | None = None) -> int: ...

    def get(self, document_id: UUID) -> StockReceiptDocument | None: ...


class StockWriteOffRepository(Protocol):
    def create(self, document: StockWriteOffDocument) -> None: ...

    def get_header_for_update(self, document_id: UUID) -> StockWriteOffHeader | None: ...

    def save(self, document: StockWriteOffDocument) -> None: ...

    def list_headers(
        self,
        *,
        filters: DocumentFilters | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[StockWriteOffHeader]: ...

    def count_headers(self, *, filters: DocumentFilters | None = None) -> int: ...

    def get(self, document_id: UUID) -> StockWriteOffDocument | None: ...
