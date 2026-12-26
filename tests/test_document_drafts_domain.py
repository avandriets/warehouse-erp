from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from uuid import UUID, uuid4

import pytest

from warehouse_erp.documents.domain.base import DocumentStatus
from warehouse_erp.documents.domain.stock_receipt import (
    StockReceiptDocument,
    StockReceiptHeader,
    StockReceiptLine,
)
from warehouse_erp.documents.domain.stock_write_off import (
    StockWriteOffDocument,
    StockWriteOffHeader,
    StockWriteOffLine,
)
from warehouse_erp.shared.errors import ValidationError


def make_draft(kind="receipt", **changes):
    lines = changes.pop("lines", ())
    fields = dict(
        document_date=datetime(2026, 10, 18, 12, tzinfo=UTC),
        author_id=uuid4(),
        warehouse_id=uuid4(),
    )
    if kind == "write_off":
        fields["reason_id"] = uuid4()
    fields.update(changes)
    header_model = StockReceiptHeader if kind == "receipt" else StockWriteOffHeader
    document_model = StockReceiptDocument if kind == "receipt" else StockWriteOffDocument
    return document_model(header=header_model(**fields), lines=lines)


def make_line(kind="receipt", **changes):
    fields = dict(
        document_id=uuid4(),
        product_id=uuid4(),
        quantity=Decimal("2.5"),
        unit_id=uuid4(),
        line_number=1,
    )
    if kind == "receipt":
        fields["price"] = Decimal("12.34")
    fields.update(changes)
    model = StockReceiptLine if kind == "receipt" else StockWriteOffLine
    return model(**fields)


@pytest.mark.parametrize("kind", ["receipt", "write_off"])
def test_new_draft_has_uuid_and_no_posting_state(kind):
    draft = make_draft(kind)
    assert isinstance(draft.header.id, UUID)
    assert draft.header.id != make_draft(kind).header.id
    assert draft.lines == ()
    assert draft.header.status == DocumentStatus.DRAFT


@pytest.mark.parametrize("kind", ["receipt", "write_off"])
@pytest.mark.parametrize("status", list(DocumentStatus))
def test_header_can_restore_a_persisted_status(kind, status):
    assert make_draft(kind, status=status).header.status is status


@pytest.mark.parametrize("kind", ["receipt", "write_off"])
def test_header_rejects_an_invalid_status(kind):
    with pytest.raises(ValidationError, match="status"):
        make_draft(kind, status="UNKNOWN")


@pytest.mark.parametrize("kind", ["receipt", "write_off"])
def test_lines_have_stable_identity_when_reordered(kind):
    draft = make_draft(kind)
    line = make_line(kind, document_id=draft.header.id)
    edited = replace(line, line_number=2)
    assert isinstance(line.id, UUID)
    assert edited.id == line.id
    assert edited.document_id == draft.header.id
    assert replace(draft, lines=(edited,)).lines == (edited,)


def test_receipt_amount_is_derived_from_decimal_quantity_and_unit_price():
    line = make_line(quantity=Decimal("0.3"), price=Decimal("0.1"))
    assert line.amount == Decimal("0.03")
    assert replace(line, quantity=Decimal("0.4")).amount == Decimal("0.04")
    assert make_line(price=Decimal("0")).amount == 0
    with pytest.raises(TypeError):
        replace(line, amount=Decimal("100"))


def test_receipt_amount_preserves_full_storage_precision_despite_decimal_context():
    line = make_line(
        quantity=Decimal("999999999999999.999999999"),
        price=Decimal("999999999999999.999999999"),
    )
    with localcontext() as context:
        context.prec = 10
        assert line.amount == Decimal("999999999999999999999998000000.000000000000000001")


@pytest.mark.parametrize("kind", ["receipt", "write_off"])
@pytest.mark.parametrize(
    "quantity",
    [
        Decimal("0"),
        Decimal("-1"),
        Decimal("NaN"),
        Decimal("Infinity"),
        0.1,
    ],
)
def test_invalid_quantities_are_rejected(kind, quantity):
    with pytest.raises(ValidationError, match="quantity"):
        make_line(kind, quantity=quantity)


@pytest.mark.parametrize(
    "price",
    [
        Decimal("-1"),
        Decimal("NaN"),
        Decimal("Infinity"),
        0.1,
    ],
)
def test_invalid_receipt_prices_are_rejected(price):
    with pytest.raises(ValidationError, match="price"):
        make_line(price=price)


@pytest.mark.parametrize("kind", ["receipt", "write_off"])
@pytest.mark.parametrize("number", [0, -1, True, 1.5])
def test_line_number_must_be_a_positive_integer(kind, number):
    with pytest.raises(ValidationError, match="line_number"):
        make_line(kind, line_number=number)


@pytest.mark.parametrize("kind", ["receipt", "write_off"])
def test_foreign_document_line_is_rejected(kind):
    with pytest.raises(ValidationError, match="belong"):
        make_draft(kind, lines=(make_line(kind),))


@pytest.mark.parametrize("kind", ["receipt", "write_off"])
@pytest.mark.parametrize("duplicate", ["id", "product_id", "line_number"])
def test_duplicate_line_id_product_or_number_is_rejected(kind, duplicate):
    draft = make_draft(kind)
    first = make_line(kind, document_id=draft.header.id)
    second = make_line(kind, document_id=draft.header.id, line_number=2)
    second = replace(second, **{duplicate: getattr(first, duplicate)})
    with pytest.raises(ValidationError, match="Duplicate"):
        replace(draft, lines=(first, second))


@pytest.mark.parametrize("kind", ["receipt", "write_off"])
def test_different_products_are_allowed_in_the_same_document(kind):
    draft = make_draft(kind)
    lines = (
        make_line(kind, document_id=draft.header.id),
        make_line(kind, document_id=draft.header.id, line_number=2),
    )
    assert replace(draft, lines=lines).lines == lines


@pytest.mark.parametrize("kind", ["receipt", "write_off"])
def test_document_and_lines_cannot_be_mutated_bypassing_validation(kind):
    draft = make_draft(kind)
    line = make_line(kind, document_id=draft.header.id)
    with pytest.raises(FrozenInstanceError):
        line.quantity = Decimal("-1")
    with pytest.raises(FrozenInstanceError):
        draft.lines = (line,)
    with pytest.raises(ValidationError, match="tuple"):
        replace(draft, lines=[line])


def test_write_off_requires_a_reason_and_has_no_manual_price():
    with pytest.raises(ValidationError, match="reason_id"):
        make_draft("write_off", reason_id=None)
    with pytest.raises(TypeError):
        make_line("write_off", price=Decimal("10"))


@pytest.mark.parametrize("kind,other", [("receipt", "write_off"), ("write_off", "receipt")])
def test_document_rejects_lines_of_another_type(kind, other):
    draft = make_draft(kind)
    with pytest.raises(ValidationError, match="type"):
        replace(draft, lines=(make_line(other, document_id=draft.header.id),))


@pytest.mark.parametrize("kind,other", [("receipt", "write_off"), ("write_off", "receipt")])
def test_document_rejects_header_of_another_type(kind, other):
    with pytest.raises(ValidationError, match="Header type"):
        replace(make_draft(kind), header=make_draft(other).header)


@pytest.mark.parametrize("kind", ["receipt", "write_off"])
def test_changing_header_preserves_identity_and_rechecks_line_ownership(kind):
    draft = make_draft(kind)
    line = make_line(kind, document_id=draft.header.id)
    draft = replace(draft, lines=(line,))
    edited = replace(draft, header=replace(draft.header, comment="Inventory correction"))
    assert edited.header.id == draft.header.id
    assert edited.header.comment == "Inventory correction"
    assert edited.lines == draft.lines
    with pytest.raises(ValidationError, match="belong"):
        replace(draft, header=replace(draft.header, id=uuid4()))
