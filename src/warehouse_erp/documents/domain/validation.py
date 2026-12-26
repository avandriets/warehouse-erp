"""Typed reference snapshots and draft rules, with no persistence dependencies."""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from warehouse_erp.inventory.domain.policies import WarehouseInventoryPolicy
from warehouse_erp.shared.errors import NotFoundError, ValidationError


@dataclass(frozen=True, slots=True)
class DocumentSavePolicy:
    accounting_timezone: str
    changes_locked_through: date | None

    def validate_date(self, value: datetime) -> None:
        if self.changes_locked_through is None:
            return
        aware = value if value.tzinfo else value.replace(tzinfo=UTC)
        if (
            aware.astimezone(ZoneInfo(self.accounting_timezone)).date()
            <= self.changes_locked_through
        ):
            raise ValidationError("Document date is within the locked period")


@dataclass(frozen=True, slots=True)
class WarehouseReference:
    id: UUID
    active: bool
    address_storage_enabled: bool
    inventory_policy: WarehouseInventoryPolicy

    def validate_draft(self) -> None:
        if not self.active:
            raise ValidationError("Warehouse is inactive")
        if self.address_storage_enabled:
            raise ValidationError("Address-based document entry is not implemented yet")


@dataclass(frozen=True, slots=True)
class ProductReference:
    id: UUID
    active: bool
    storage_unit_id: UUID
    batch_expiry_required: bool

    def validate_line(self, unit_id: UUID, warehouse: WarehouseReference) -> None:
        if not self.active:
            raise ValidationError("Product is inactive")
        if unit_id != self.storage_unit_id:
            raise ValidationError(
                "Use the product's stock unit; document unit conversion is pending"
            )
        warehouse.inventory_policy.validate_product(
            batch_expiry_required=self.batch_expiry_required
        )


@dataclass(frozen=True, slots=True)
class UnitReference:
    id: UUID
    active: bool


@dataclass(frozen=True, slots=True)
class ReasonReference:
    id: UUID
    active: bool


def require_active_reference[Reference: (UnitReference, ReasonReference)](
    reference: Reference | None,
    name: str,
) -> Reference:
    if reference is None:
        raise NotFoundError(f"{name} not found")
    if not reference.active:
        raise ValidationError(f"{name} is inactive")
    return reference
