from typing import Protocol
from uuid import UUID

from warehouse_erp.warehouse.domain.entities import Location, Warehouse


class WarehouseRepository(Protocol):
    def add(self, item: Warehouse) -> None: ...
    def save(self, item: Warehouse) -> None: ...
    def get(self, item_id: UUID) -> Warehouse | None: ...
    def get_by_code(self, code: str) -> Warehouse | None: ...
    def list(
        self,
        *,
        active: bool | None,
        allowed_ids: frozenset[UUID] | None,
        limit: int,
        offset: int,
        q: str | None = None,
    ) -> list[Warehouse]: ...
    def count(
        self, *, active: bool | None, allowed_ids: frozenset[UUID] | None, q: str | None
    ) -> int: ...


class LocationRepository(Protocol):
    def add(self, item: Location) -> None: ...
    def save(self, item: Location) -> None: ...
    def get(self, item_id: UUID) -> Location | None: ...
    def get_by_code(self, warehouse_id: UUID, code: str) -> Location | None: ...
    def list(
        self,
        *,
        warehouse_id: UUID,
        parent_id: UUID | None,
        root_only: bool,
        active: bool | None,
        limit: int,
        offset: int,
    ) -> list[Location]: ...
    def has_active_children(self, parent_id: UUID) -> bool: ...
    def has_active_in_warehouse(self, warehouse_id: UUID) -> bool: ...


class WarehouseUnitOfWork(Protocol):
    warehouses: WarehouseRepository
    locations: LocationRepository

    def commit(self) -> None: ...
    def rollback(self) -> None: ...
