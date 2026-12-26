from copy import deepcopy
from uuid import uuid4

import pytest
from pydantic import ValidationError

from warehouse_erp.documents.api.schemas import (
    StockReceiptCreate,
    StockReceiptUpdate,
    StockWriteOffCreate,
    StockWriteOffUpdate,
)
from warehouse_erp.main import create_app


def payload(kind="receipt", *, identifiers=True):
    result = {
        "header": {
            "document_date": "2026-10-22T12:00:00Z",
            "warehouse_id": str(uuid4()),
            "comment": "Opening balances",
        },
        "lines": [
            {
                "product_id": str(uuid4()),
                "unit_id": str(uuid4()),
                "quantity": "1.123456789",
                "line_number": 1,
            }
        ],
    }
    if kind == "receipt":
        result["lines"][0]["price"] = "2.123456789"
    else:
        result["header"]["reason_id"] = str(uuid4())
    if identifiers:
        result["header"]["id"] = str(uuid4())
        result["lines"][0]["id"] = str(uuid4())
    return result


@pytest.mark.parametrize(
    "schema,kind", [(StockReceiptCreate, "receipt"), (StockWriteOffCreate, "write_off")]
)
def test_generated_ids_exact_decimals_and_empty_draft_defaults(schema, kind):
    parsed = schema.model_validate(payload(kind, identifiers=False))
    assert parsed.header.id and parsed.lines[0].id
    assert str(parsed.lines[0].quantity) == "1.123456789"
    assert schema.model_validate({"header": payload(kind)["header"]}).lines == ()


@pytest.mark.parametrize(
    "field,value",
    [
        ("quantity", "0"),
        ("quantity", "-1"),
        ("quantity", "0.0000000001"),
        ("quantity", "1000000000000000"),
        ("quantity", "NaN"),
        ("quantity", "Infinity"),
        ("quantity", True),
        ("price", "-1"),
        ("price", "0.0000000001"),
        ("price", "1000000000000000"),
        ("price", "Infinity"),
        ("price", "NaN"),
        ("line_number", 0),
        ("line_number", 2**31),
        ("line_number", True),
        ("line_number", 1.5),
        ("line_number", 1.0),
        ("unit_id", "invalid"),
    ],
)
def test_invalid_line_values_are_rejected_before_persistence(field, value):
    body = payload()
    body["lines"][0][field] = value
    with pytest.raises(ValidationError):
        StockReceiptCreate.model_validate(body)


@pytest.mark.parametrize(
    "field,value",
    [
        ("author_id", str(uuid4())),
        ("status", "POSTED"),
        ("auto_number", 1),
        ("number", "MANUAL"),
        ("created_at", "2026-10-22T12:00:00Z"),
        ("updated_at", "2026-10-22T12:00:00Z"),
    ],
)
@pytest.mark.parametrize(
    "schema,kind", [(StockReceiptCreate, "receipt"), (StockWriteOffCreate, "write_off")]
)
def test_server_owned_header_fields_cannot_be_written(schema, kind, field, value):
    body = payload(kind)
    body["header"][field] = value
    with pytest.raises(ValidationError):
        schema.model_validate(body)


@pytest.mark.parametrize(
    "field,value",
    [
        ("document_id", str(uuid4())),
        ("amount", "100"),
        ("created_at", "2026-10-22T12:00:00Z"),
        ("updated_at", "2026-10-22T12:00:00Z"),
    ],
)
def test_server_owned_line_fields_cannot_be_written(field, value):
    body = payload()
    body["lines"][0][field] = value
    with pytest.raises(ValidationError):
        StockReceiptCreate.model_validate(body)


def test_write_off_has_no_price_and_requires_reason():
    body = payload("write_off")
    body["lines"][0]["price"] = "1"
    with pytest.raises(ValidationError):
        StockWriteOffCreate.model_validate(body)
    del body["lines"][0]["price"]
    del body["header"]["reason_id"]
    with pytest.raises(ValidationError):
        StockWriteOffCreate.model_validate(body)


@pytest.mark.parametrize(
    "schema,kind", [(StockReceiptUpdate, "receipt"), (StockWriteOffUpdate, "write_off")]
)
def test_update_requires_complete_lines_and_uses_url_identity(schema, kind):
    body = payload(kind)
    with pytest.raises(ValidationError):
        schema.model_validate(body)  # No header UUID in an update body.
    del body["header"]["id"]
    schema.model_validate(body)
    missing_lines = deepcopy(body)
    del missing_lines["lines"]
    with pytest.raises(ValidationError):
        schema.model_validate(missing_lines)
    body["lines"] = []
    assert schema.model_validate(body).lines == ()


def test_openapi_exposes_eight_authenticated_draft_operations_and_no_posting():
    paths = create_app().openapi()["paths"]
    for kind in ["stock-receipts", "stock-write-offs"]:
        base = f"/api/documents/{kind}"
        assert set(paths[base]) == {"post", "get"}
        assert set(paths[base + "/{document_id}"]) == {"put", "get"}
        assert all(
            operation["security"]
            for path in [base, base + "/{document_id}"]
            for operation in paths[path].values()
        )
        assert base + "/{document_id}/post" not in paths
