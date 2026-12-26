from datetime import UTC, datetime
from uuid import uuid4

import pytest

from warehouse_erp.documents.domain.numbering import MAX_SEQUENCE, DocumentNumberingPolicy
from warehouse_erp.documents.domain.stock_receipt import StockReceiptHeader
from warehouse_erp.shared.errors import ValidationError


def test_number_format_has_prefix_and_minimum_width_without_year():
    policy = DocumentNumberingPolicy(prefix="ОПР-", numeric_width=3)
    assert policy.format(1) == "ОПР-001"
    assert policy.format(1000) == "ОПР-1000"
    assert DocumentNumberingPolicy().format(1) == "000001"
    assert policy.format(MAX_SEQUENCE) == f"ОПР-{MAX_SEQUENCE}"


@pytest.mark.parametrize("sequence", [0, -1, True, MAX_SEQUENCE + 1])
def test_sequence_exhaustion_and_invalid_values_are_rejected(sequence):
    with pytest.raises(ValidationError, match="sequence"):
        DocumentNumberingPolicy().format(sequence)


@pytest.mark.parametrize(
    "values",
    [
        {"numeric_width": 0},
        {"numeric_width": 19},
        {"prefix": "X" * 33},
    ],
)
def test_invalid_policy_is_rejected(values):
    with pytest.raises(ValidationError):
        DocumentNumberingPolicy(**values)


@pytest.mark.parametrize("auto_number", [0, -1, True, MAX_SEQUENCE + 1])
def test_header_rejects_invalid_numeric_identifiers(auto_number):
    with pytest.raises(ValidationError, match="auto_number"):
        StockReceiptHeader(
            document_date=datetime.now(UTC),
            author_id=uuid4(),
            warehouse_id=uuid4(),
            auto_number=auto_number,
        )
