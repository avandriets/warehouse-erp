"""Authorized draft operations. Save, Post and Unpost remain separate use cases."""

from dataclasses import asdict, replace
from uuid import UUID

from warehouse_erp.documents.application.commands import SaveStockReceipt, SaveStockWriteOff
from warehouse_erp.documents.application.ports import DocumentsUnitOfWork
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
from warehouse_erp.documents.domain.validation import DocumentSavePolicy, require_active_reference
from warehouse_erp.identity.domain.entities import CurrentUser, ScopeType, UserStatus
from warehouse_erp.inventory.permissions import InventoryPermission
from warehouse_erp.shared.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
)


def _allowed_warehouses(
    actor: CurrentUser, permission: InventoryPermission
) -> frozenset[UUID] | None:
    if actor.status is not UserStatus.ACTIVE:
        raise ForbiddenError("User account is not active")
    if actor.has_permission(permission):
        return None
    allowed = frozenset(
        grant.scope_id
        for grant in actor.grants
        if grant.permission_code == permission
        and grant.scope_type is ScopeType.WAREHOUSE
        and grant.scope_id is not None
    )
    if not allowed:
        raise ForbiddenError(f"Permission required: {permission}")
    return allowed


def _require_warehouse(
    actor: CurrentUser, permission: InventoryPermission, warehouse_id: UUID
) -> None:
    allowed = _allowed_warehouses(actor, permission)
    if allowed is not None and warehouse_id not in allowed:
        raise ForbiddenError(f"Permission required for warehouse: {permission}")


class DocumentsService:
    def __init__(self, unit_of_work: DocumentsUnitOfWork) -> None:
        self.uow = unit_of_work

    def create_receipt(self, command: SaveStockReceipt, actor: CurrentUser) -> StockReceiptDocument:
        return self._save_receipt(command, actor, create=True)

    def update_receipt(self, command: SaveStockReceipt, actor: CurrentUser) -> StockReceiptDocument:
        return self._save_receipt(command, actor, create=False)

    def create_write_off(
        self, command: SaveStockWriteOff, actor: CurrentUser
    ) -> StockWriteOffDocument:
        return self._save_write_off(command, actor, create=True)

    def update_write_off(
        self, command: SaveStockWriteOff, actor: CurrentUser
    ) -> StockWriteOffDocument:
        return self._save_write_off(command, actor, create=False)

    def get_receipt(self, document_id: UUID, actor: CurrentUser) -> StockReceiptDocument:
        _allowed_warehouses(actor, InventoryPermission.READ)
        document = self.uow.receipts.get(document_id)
        if document is None:
            raise NotFoundError("Stock receipt not found")
        _require_warehouse(actor, InventoryPermission.READ, document.header.warehouse_id)
        return document

    def get_write_off(self, document_id: UUID, actor: CurrentUser) -> StockWriteOffDocument:
        _allowed_warehouses(actor, InventoryPermission.READ)
        document = self.uow.write_offs.get(document_id)
        if document is None:
            raise NotFoundError("Stock write-off not found")
        _require_warehouse(actor, InventoryPermission.READ, document.header.warehouse_id)
        return document

    def list_receipts(
        self,
        actor: CurrentUser,
        *,
        filters: DocumentFilters | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[StockReceiptHeader], int]:
        scoped = self._read_filters(actor, filters)
        return (
            self.uow.receipts.list_headers(filters=scoped, limit=limit, offset=offset),
            self.uow.receipts.count_headers(filters=scoped),
        )

    def list_write_offs(
        self,
        actor: CurrentUser,
        *,
        filters: DocumentFilters | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[StockWriteOffHeader], int]:
        scoped = self._read_filters(actor, filters)
        return (
            self.uow.write_offs.list_headers(filters=scoped, limit=limit, offset=offset),
            self.uow.write_offs.count_headers(filters=scoped),
        )

    def _read_filters(self, actor: CurrentUser, filters: DocumentFilters | None) -> DocumentFilters:
        allowed = _allowed_warehouses(actor, InventoryPermission.READ)
        result = filters or DocumentFilters()
        if result.allowed_warehouse_ids is not None:
            allowed = (
                result.allowed_warehouse_ids
                if allowed is None
                else allowed & result.allowed_warehouse_ids
            )
        return replace(result, allowed_warehouse_ids=allowed)

    def _save_receipt(
        self,
        command: SaveStockReceipt,
        actor: CurrentUser,
        *,
        create: bool,
    ) -> StockReceiptDocument:
        permission = (
            InventoryPermission.CREATE_DOCUMENT if create else InventoryPermission.EDIT_DOCUMENT
        )
        _require_warehouse(actor, permission, command.warehouse_id)
        with self.uow.transaction():
            policy = self.uow.references.save_policy()
            if create:
                header = StockReceiptHeader(
                    id=command.id,
                    document_date=command.document_date,
                    warehouse_id=command.warehouse_id,
                    author_id=actor.user_id,
                    comment=command.comment,
                )
            else:
                stored = self.uow.receipts.get_header_for_update(command.id)
                self._validate_edit(stored, actor, policy)
                header = replace(
                    stored,
                    document_date=command.document_date,
                    warehouse_id=command.warehouse_id,
                    comment=command.comment,
                )
            document = StockReceiptDocument(
                header=header,
                lines=tuple(
                    StockReceiptLine(document_id=command.id, **asdict(line))
                    for line in command.lines
                ),
            )
            policy.validate_date(header.document_date)
            self._validate_references(document)
            if create:
                self.uow.receipts.create(document)
            else:
                self.uow.receipts.save(document)
            saved = self.uow.receipts.get(command.id)
            if saved is None:
                raise RuntimeError("Saved stock receipt was not found")
        return saved

    def _save_write_off(
        self,
        command: SaveStockWriteOff,
        actor: CurrentUser,
        *,
        create: bool,
    ) -> StockWriteOffDocument:
        permission = (
            InventoryPermission.CREATE_DOCUMENT if create else InventoryPermission.EDIT_DOCUMENT
        )
        _require_warehouse(actor, permission, command.warehouse_id)
        with self.uow.transaction():
            policy = self.uow.references.save_policy()
            if create:
                header = StockWriteOffHeader(
                    id=command.id,
                    document_date=command.document_date,
                    warehouse_id=command.warehouse_id,
                    author_id=actor.user_id,
                    comment=command.comment,
                    reason_id=command.reason_id,
                )
            else:
                stored = self.uow.write_offs.get_header_for_update(command.id)
                self._validate_edit(stored, actor, policy)
                header = replace(
                    stored,
                    document_date=command.document_date,
                    warehouse_id=command.warehouse_id,
                    comment=command.comment,
                    reason_id=command.reason_id,
                )
            document = StockWriteOffDocument(
                header=header,
                lines=tuple(
                    StockWriteOffLine(document_id=command.id, **asdict(line))
                    for line in command.lines
                ),
            )
            policy.validate_date(header.document_date)
            self._validate_references(document)
            require_active_reference(
                self.uow.references.reason(header.reason_id), "Write-off reason"
            )
            if create:
                self.uow.write_offs.create(document)
            else:
                self.uow.write_offs.save(document)
            saved = self.uow.write_offs.get(command.id)
            if saved is None:
                raise RuntimeError("Saved stock write-off was not found")
        return saved

    def _validate_edit(
        self,
        header: StockReceiptHeader | StockWriteOffHeader | None,
        actor: CurrentUser,
        policy: DocumentSavePolicy,
    ) -> None:
        if header is None:
            raise NotFoundError("Document not found")
        _require_warehouse(actor, InventoryPermission.EDIT_DOCUMENT, header.warehouse_id)
        if header.status is not DocumentStatus.DRAFT:
            raise ConflictError("Unpost the document before saving changes")
        policy.validate_date(header.document_date)

    def _validate_references(self, document: StockReceiptDocument | StockWriteOffDocument) -> None:
        warehouse = self.uow.references.warehouse(document.header.warehouse_id)
        if warehouse is None:
            raise NotFoundError("Warehouse not found")
        warehouse.validate_draft()
        products = self.uow.references.products({line.product_id for line in document.lines})
        units = self.uow.references.units({line.unit_id for line in document.lines})
        for line in document.lines:
            product = products.get(line.product_id)
            if product is None:
                raise NotFoundError("Product not found")
            require_active_reference(units.get(line.unit_id), "Unit")
            product.validate_line(line.unit_id, warehouse)
