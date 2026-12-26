"""Shared document fields and validation; these classes do not define database tables."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from warehouse_erp.shared.errors import ValidationError


class DocumentStatus(StrEnum):
    DRAFT = "DRAFT"
    POSTED = "POSTED"


def utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _validate_decimal(value: Decimal, name: str, *, positive: bool) -> None:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValidationError(f"{name} must be a finite Decimal")
    if value < 0 or (positive and value == 0):
        requirement = "positive" if positive else "nonnegative"
        raise ValidationError(f"{name} must be {requirement}")


@dataclass(frozen=True, slots=True, kw_only=True)
class BaseDocumentLine:
    document_id: UUID
    product_id: UUID
    quantity: Decimal
    unit_id: UUID
    line_number: int
    id: UUID = field(default_factory=uuid4)
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        _validate_decimal(self.quantity, "quantity", positive=True)
        if type(self.line_number) is not int or self.line_number < 1:
            raise ValidationError("line_number must be a positive integer")


def _validate_lines(
    document_id: UUID,
    lines: tuple[BaseDocumentLine, ...],
    expected_type: type[BaseDocumentLine],
) -> None:
    if not isinstance(lines, tuple):
        raise ValidationError("lines must be an immutable tuple")
    ids: set[UUID] = set()
    products: set[UUID] = set()
    numbers: set[int] = set()
    for line in lines:
        if not isinstance(line, expected_type):
            raise ValidationError("Line type must match the document type")
        if line.document_id != document_id:
            raise ValidationError("Line must belong to this document")
        if line.id in ids:
            raise ValidationError("Duplicate line id")
        if line.product_id in products:
            raise ValidationError("Duplicate product in document")
        if line.line_number in numbers:
            raise ValidationError("Duplicate line_number in document")
        ids.add(line.id)
        products.add(line.product_id)
        numbers.add(line.line_number)


@dataclass(frozen=True, slots=True, kw_only=True)
class BaseDocumentHeader:
    document_date: datetime
    author_id: UUID
    warehouse_id: UUID
    id: UUID = field(default_factory=uuid4)
    auto_number: int | None = None
    number: str | None = None
    comment: str | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    status: DocumentStatus = DocumentStatus.DRAFT

    def __post_init__(self) -> None:
        if self.auto_number is not None and (
            type(self.auto_number) is not int or not 1 <= self.auto_number <= 10**18 - 1
        ):
            raise ValidationError("auto_number must be a positive sequence value")
        if not isinstance(self.status, DocumentStatus):
            raise ValidationError("status must be a DocumentStatus")
