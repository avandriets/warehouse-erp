"""Editable document input. Author, status, numbers and audit dates are server-owned."""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4


@dataclass(frozen=True, slots=True, kw_only=True)
class WriteOffLineInput:
    product_id: UUID
    quantity: Decimal
    unit_id: UUID
    line_number: int
    id: UUID = field(default_factory=uuid4)


@dataclass(frozen=True, slots=True, kw_only=True)
class ReceiptLineInput(WriteOffLineInput):
    price: Decimal


@dataclass(frozen=True, slots=True, kw_only=True)
class SaveStockReceipt:
    document_date: datetime
    warehouse_id: UUID
    id: UUID = field(default_factory=uuid4)
    comment: str | None = None
    lines: tuple[ReceiptLineInput, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class SaveStockWriteOff:
    document_date: datetime
    warehouse_id: UUID
    reason_id: UUID
    id: UUID = field(default_factory=uuid4)
    comment: str | None = None
    lines: tuple[WriteOffLineInput, ...] = ()
