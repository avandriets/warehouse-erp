"""Pure display-number formatting; allocation belongs to MariaDB."""

from dataclasses import dataclass

from warehouse_erp.shared.errors import ValidationError

MAX_SEQUENCE = 10**18 - 1


@dataclass(frozen=True, slots=True, kw_only=True)
class DocumentNumberingPolicy:
    prefix: str = ""
    numeric_width: int = 6

    def __post_init__(self) -> None:
        if len(self.prefix) > 32 or not 1 <= self.numeric_width <= 18:
            raise ValidationError("Invalid document numbering format")

    def format(self, sequence: int) -> str:
        if type(sequence) is not int or not 1 <= sequence <= MAX_SEQUENCE:
            raise ValidationError("Document number sequence is exhausted or invalid")
        return f"{self.prefix}{sequence:0{self.numeric_width}d}"
