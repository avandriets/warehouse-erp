"""Stock capitalization document and its lines."""

from dataclasses import dataclass
from decimal import Decimal, localcontext

from warehouse_erp.documents.domain.base import (
    BaseDocumentHeader,
    BaseDocumentLine,
    _validate_decimal,
    _validate_lines,
)
from warehouse_erp.shared.errors import ValidationError


@dataclass(frozen=True, slots=True, kw_only=True)
class StockReceiptLine(BaseDocumentLine):
    price: Decimal

    def __post_init__(self) -> None:
        BaseDocumentLine.__post_init__(self)
        _validate_decimal(self.price, "price", positive=False)

    @property
    def amount(self) -> Decimal:
        """Unrounded line amount; currency rounding belongs to a later step."""
        with localcontext() as context:
            context.prec = max(
                context.prec,
                len(self.quantity.as_tuple().digits) + len(self.price.as_tuple().digits),
            )
            return self.quantity * self.price


@dataclass(frozen=True, slots=True, kw_only=True)
class StockReceiptHeader(BaseDocumentHeader):
    """Header fields of a stock capitalization document."""


@dataclass(frozen=True, slots=True, kw_only=True)
class StockReceiptDocument:
    header: StockReceiptHeader
    lines: tuple[StockReceiptLine, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.header, StockReceiptHeader):
            raise ValidationError("Header type must match the document type")
        _validate_lines(self.header.id, self.lines, StockReceiptLine)
