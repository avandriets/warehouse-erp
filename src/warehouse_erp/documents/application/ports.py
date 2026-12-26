"""Infrastructure contracts needed by document use cases."""

from contextlib import AbstractContextManager
from typing import Protocol
from uuid import UUID

from warehouse_erp.documents.domain.repositories import (
    StockReceiptRepository,
    StockWriteOffRepository,
)
from warehouse_erp.documents.domain.validation import (
    DocumentSavePolicy,
    ProductReference,
    ReasonReference,
    UnitReference,
    WarehouseReference,
)


class DocumentReferences(Protocol):
    """Read current snapshots with compatible shared locks for the save transaction."""

    def save_policy(self) -> DocumentSavePolicy: ...
    def warehouse(self, warehouse_id: UUID) -> WarehouseReference | None: ...
    def products(self, product_ids: set[UUID]) -> dict[UUID, ProductReference]: ...
    def units(self, unit_ids: set[UUID]) -> dict[UUID, UnitReference]: ...
    def reason(self, reason_id: UUID) -> ReasonReference | None: ...


class DocumentsUnitOfWork(Protocol):
    receipts: StockReceiptRepository
    write_offs: StockWriteOffRepository
    references: DocumentReferences

    def transaction(self) -> AbstractContextManager[None]: ...
