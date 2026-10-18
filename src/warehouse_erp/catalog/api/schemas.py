from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from warehouse_erp.catalog.domain.entities import (
    MeasurementUse,
    PackageSetKind,
    UnitDimension,
)


class CategoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    parent_id: UUID | None = None
    description: str | None = None


class CategoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    parent_id: UUID | None = None
    description: str | None = None
    active: bool | None = None


class CategoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    parent_id: UUID | None
    code: str
    name: str
    description: str | None
    active: bool
    created_at: datetime
    updated_at: datetime


class CategoryReference(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    name: str
    active: bool


class CategoryListItemResponse(CategoryResponse):
    parent: CategoryReference | None = None


class CategoryPageResponse(BaseModel):
    items: list[CategoryListItemResponse]
    ancestors: list[CategoryReference] = Field(default_factory=list)
    total: int = Field(ge=0)


class UnitCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    symbol: str = Field(min_length=1, max_length=32)
    dimension: UnitDimension
    display_decimal_places: int = Field(default=3, ge=0, le=9)
    precision: int = Field(default=3, ge=0, le=6)
    classifier_code: str | None = Field(default=None, max_length=32)
    base_unit_id: UUID | None = None
    factor_to_base: Decimal | None = Field(default=None, gt=0, max_digits=24, decimal_places=9)


class UnitUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    symbol: str | None = Field(default=None, min_length=1, max_length=32)
    dimension: UnitDimension | None = None
    classifier_code: str | None = Field(default=None, max_length=32)
    display_decimal_places: int | None = Field(default=None, ge=0, le=9)
    precision: int | None = Field(default=None, ge=0, le=6)
    active: bool | None = None


class UnitResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    name: str
    symbol: str
    dimension: UnitDimension
    classifier_code: str | None
    base_unit_id: UUID | None
    factor_to_base: Decimal | None
    display_decimal_places: int
    precision: int
    active: bool
    created_at: datetime
    updated_at: datetime


class UnitReference(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    name: str
    symbol: str
    dimension: UnitDimension
    active: bool


class UnitListItemResponse(UnitResponse):
    base_unit: UnitReference | None = None


class UnitPageResponse(BaseModel):
    items: list[UnitListItemResponse]
    total: int = Field(ge=0)


class PackageSetCreate(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    kind: PackageSetKind = PackageSetKind.SHARED


class PackageSetUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    active: bool | None = None


class PackageSetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    code: str
    name: str
    kind: PackageSetKind
    active: bool
    created_at: datetime
    updated_at: datetime


class PackageCreate(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    unit_id: UUID
    contains_quantity: Decimal = Field(gt=0, max_digits=24, decimal_places=9)
    contains_unit_id: UUID | None = None
    contains_package_id: UUID | None = None
    weight: Decimal | None = Field(default=None, gt=0, max_digits=24, decimal_places=9)
    weight_unit_id: UUID | None = None
    volume: Decimal | None = Field(default=None, gt=0, max_digits=24, decimal_places=9)
    volume_unit_id: UUID | None = None
    length: Decimal | None = Field(default=None, gt=0, max_digits=24, decimal_places=9)
    width: Decimal | None = Field(default=None, gt=0, max_digits=24, decimal_places=9)
    height: Decimal | None = Field(default=None, gt=0, max_digits=24, decimal_places=9)
    dimension_unit_id: UUID | None = None


class PackageUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    contains_quantity: Decimal | None = Field(default=None, gt=0, max_digits=24, decimal_places=9)
    contains_package_id: UUID | None = None
    contains_unit_id: UUID | None = None
    active: bool | None = None


class PackageResponse(PackageCreate):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    package_set_id: UUID
    active: bool
    created_at: datetime
    updated_at: datetime


class ProductMeasurementCreate(BaseModel):
    unit_id: UUID
    storage_quantity: Decimal = Field(gt=0, max_digits=24, decimal_places=9)
    measured_quantity: Decimal = Field(gt=0, max_digits=24, decimal_places=9)
    use: MeasurementUse = MeasurementUse.REFERENCE_ONLY
    is_report_unit: bool = False


class ProductMeasurementUpdate(BaseModel):
    storage_quantity: Decimal | None = Field(default=None, gt=0, max_digits=24, decimal_places=9)
    measured_quantity: Decimal | None = Field(default=None, gt=0, max_digits=24, decimal_places=9)
    use: MeasurementUse | None = None
    is_report_unit: bool | None = None
    active: bool | None = None


class ProductMeasurementResponse(ProductMeasurementCreate):
    unit: UnitReference | None = None
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    product_id: UUID
    active: bool
    created_at: datetime
    updated_at: datetime


class ProductBarcodeCreate(BaseModel):
    value: str = Field(min_length=1, max_length=128)
    package_id: UUID | None = None


class ProductBarcodeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: bool | None = None
    value: str | None = Field(default=None, min_length=1, max_length=128)
    package_id: UUID | None = None


class ProductBarcodeResponse(ProductBarcodeCreate):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    product_id: UUID
    active: bool
    created_at: datetime
    updated_at: datetime


class ProductConversionRequest(BaseModel):
    quantity: Decimal = Field(gt=0, max_digits=24, decimal_places=9)
    package_id: UUID | None = None
    measurement_id: UUID | None = None


class ProductConversionResponse(BaseModel):
    storage_unit_id: UUID
    storage_quantity: Decimal
    factor: Decimal


class UnitConversionRequest(BaseModel):
    quantity: Decimal = Field(gt=0, max_digits=24, decimal_places=9)
    from_unit_id: UUID
    to_unit_id: UUID


class UnitConversionResponse(BaseModel):
    quantity: Decimal
    unit_id: UUID


class InventoryPolicySchema(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    batch_expiry_required: bool = False


class ProductCreate(BaseModel):
    default_vat_rate_id: UUID | None = None
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    category_id: UUID
    storage_unit_id: UUID
    package_set_id: UUID | None = None
    description: str | None = None
    brand: str | None = Field(default=None, max_length=255)
    attributes: dict[str, Any] = Field(default_factory=dict)
    policy: InventoryPolicySchema = Field(default_factory=InventoryPolicySchema)


class ProductUpdate(BaseModel):
    default_vat_rate_id: UUID | None = None
    name: str | None = Field(default=None, min_length=1, max_length=255)
    category_id: UUID | None = None
    storage_unit_id: UUID | None = None
    package_set_id: UUID | None = None
    description: str | None = None
    brand: str | None = Field(default=None, max_length=255)
    attributes: dict[str, Any] | None = None
    policy: InventoryPolicySchema | None = None
    active: bool | None = None


class ProductResponse(BaseModel):
    default_vat_rate_id: UUID | None
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    name: str
    category_id: UUID
    storage_unit_id: UUID
    package_set_id: UUID | None
    description: str | None
    brand: str | None
    attributes: dict[str, Any]
    policy: InventoryPolicySchema
    active: bool
    created_at: datetime
    updated_at: datetime


class ProductListItemResponse(ProductResponse):
    category: CategoryReference | None = None
    storage_unit: UnitReference | None = None


class ProductPageResponse(BaseModel):
    items: list[ProductListItemResponse]
    total: int = Field(ge=0)
