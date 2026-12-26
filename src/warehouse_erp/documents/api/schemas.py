"""Editable request fields and read-only document responses."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from warehouse_erp.documents.domain.base import DocumentStatus

Quantity = Annotated[
    Decimal, Field(gt=0, lt=10**15, max_digits=24, decimal_places=9, allow_inf_nan=False)
]
Price = Annotated[
    Decimal, Field(ge=0, lt=10**15, max_digits=24, decimal_places=9, allow_inf_nan=False)
]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DocumentHeaderInput(Payload):
    document_date: datetime
    warehouse_id: UUID
    comment: str | None = None


class ReceiptCreateHeader(DocumentHeaderInput):
    id: UUID = Field(default_factory=uuid4)


class WriteOffHeaderInput(DocumentHeaderInput):
    reason_id: UUID


class WriteOffCreateHeader(WriteOffHeaderInput):
    id: UUID = Field(default_factory=uuid4)


class WriteOffLineInput(Payload):
    id: UUID = Field(default_factory=uuid4)
    product_id: UUID
    quantity: Quantity
    unit_id: UUID
    line_number: int = Field(strict=True, ge=1, le=2**31 - 1)


class ReceiptLineInput(WriteOffLineInput):
    price: Price


class StockReceiptCreate(Payload):
    header: ReceiptCreateHeader
    lines: tuple[ReceiptLineInput, ...] = ()


class StockReceiptUpdate(Payload):
    header: DocumentHeaderInput
    lines: tuple[ReceiptLineInput, ...]


class StockWriteOffCreate(Payload):
    header: WriteOffCreateHeader
    lines: tuple[WriteOffLineInput, ...] = ()


class StockWriteOffUpdate(Payload):
    header: WriteOffHeaderInput
    lines: tuple[WriteOffLineInput, ...]


class DocumentHeaderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    document_date: datetime
    auto_number: int
    number: str
    author_id: UUID
    warehouse_id: UUID
    comment: str | None
    status: DocumentStatus
    created_at: datetime
    updated_at: datetime


class WriteOffHeaderResponse(DocumentHeaderResponse):
    reason_id: UUID


class WriteOffLineResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    document_id: UUID
    product_id: UUID
    quantity: Decimal
    unit_id: UUID
    line_number: int
    created_at: datetime
    updated_at: datetime


class ReceiptLineResponse(WriteOffLineResponse):
    price: Decimal
    amount: Decimal


class StockReceiptResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    header: DocumentHeaderResponse
    lines: list[ReceiptLineResponse]


class StockWriteOffResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    header: WriteOffHeaderResponse
    lines: list[WriteOffLineResponse]


class StockReceiptPage(BaseModel):
    items: list[DocumentHeaderResponse]
    total: int = Field(ge=0)


class StockWriteOffPage(BaseModel):
    items: list[WriteOffHeaderResponse]
    total: int = Field(ge=0)
