"""Stock write-off document and its lines."""

from dataclasses import dataclass
from uuid import UUID

from warehouse_erp.documents.domain.base import (
    BaseDocumentHeader,
    BaseDocumentLine,
    _validate_lines,
)
from warehouse_erp.shared.errors import ValidationError


@dataclass(frozen=True, slots=True, kw_only=True)
class StockWriteOffLine(BaseDocumentLine):
    """Write-off uses the common line fields without manually entered cost."""


@dataclass(frozen=True, slots=True, kw_only=True)
class StockWriteOffHeader(BaseDocumentHeader):
    reason_id: UUID

    def __post_init__(self) -> None:
        BaseDocumentHeader.__post_init__(self)
        if not isinstance(self.reason_id, UUID):
            raise ValidationError("reason_id is required and must be a UUID")


@dataclass(frozen=True, slots=True, kw_only=True)
class StockWriteOffDocument:
    header: StockWriteOffHeader
    lines: tuple[StockWriteOffLine, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.header, StockWriteOffHeader):
            raise ValidationError("Header type must match the document type")
        _validate_lines(self.header.id, self.lines, StockWriteOffLine)
