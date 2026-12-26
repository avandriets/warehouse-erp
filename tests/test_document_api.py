"""HTTP contracts through the real Application service and isolated MariaDB."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from test_document_api_schemas import payload
from test_document_repositories import AUTHOR_ID, _queries, _seed
from test_document_service import actor

from warehouse_erp.catalog.infrastructure.models import ProductModel
from warehouse_erp.configuration.infrastructure.models import (
    AccountingSettingsModel,
    AdjustmentReasonModel,
)
from warehouse_erp.documents.infrastructure.models import (
    IssuedDocumentNumberModel,
    StockReceiptLineModel,
    StockReceiptModel,
    StockWriteOffLineModel,
    StockWriteOffModel,
)
from warehouse_erp.identity.api.dependencies import get_current_user
from warehouse_erp.identity.domain.entities import UserStatus
from warehouse_erp.inventory.permissions import InventoryPermission as Permission
from warehouse_erp.warehouse.infrastructure.models import WarehouseModel

NOW = datetime(2026, 10, 22, 12, tzinfo=UTC)


def setup(session_factory):
    with session_factory() as session:
        return _seed(session, NOW)


def body_for(kind, references):
    warehouses, products, unit, reason = references
    body = payload(kind)
    body["header"]["warehouse_id"] = str(warehouses[0])
    if kind == "write_off":
        body["header"]["reason_id"] = str(reason)
    body["lines"][0].update(product_id=str(products[0]), unit_id=str(unit))
    return body


def update_body(body):
    result = deepcopy(body)
    del result["header"]["id"]
    return result


def base_url(kind):
    return (
        "/api/documents/stock-receipts" if kind == "receipt" else "/api/documents/stock-write-offs"
    )


def assert_status(response, status):
    assert response.status_code == status, response.text
    return response.json()


def set_actor(client, user):
    client.app.dependency_overrides[get_current_user] = lambda: user


def test_document_http_create_retry_read_replace_delete_lines_and_lists(client, session_factory):
    references = setup(session_factory)
    for kind in ["receipt", "write_off"]:
        base = base_url(kind)
        body = body_for(kind, references)
        second = deepcopy(body["lines"][0])
        second.update(id=str(uuid4()), product_id=str(references[1][1]), line_number=2)
        body["lines"].insert(0, second)  # The server returns line-number order.
        saved = assert_status(client.post(base, json=body), 201)
        document_id = body["header"]["id"]
        url = f"{base}/{document_id}"
        assert saved["header"]["id"] == document_id
        assert saved["header"]["author_id"] == str(AUTHOR_ID)
        assert saved["header"]["status"] == "DRAFT"
        assert isinstance(saved["header"]["auto_number"], int)
        assert saved["header"]["number"]
        assert saved["header"]["created_at"].endswith("Z")
        assert [line["line_number"] for line in saved["lines"]] == [1, 2]
        assert all(line["document_id"] == document_id for line in saved["lines"])
        assert Decimal(saved["lines"][0]["quantity"]) == Decimal("1.123456789")
        if kind == "receipt":
            assert Decimal(saved["lines"][0]["amount"]) == (
                Decimal("1.123456789") * Decimal("2.123456789")
            )
        else:
            assert saved["header"]["reason_id"] == str(references[3])
            assert not {"price", "amount"} & saved["lines"][0].keys()
        assert assert_status(client.get(url), 200) == saved
        assert assert_status(client.post(base, json=body), 201) == saved
        different = deepcopy(body)
        different["header"]["comment"] = "Cannot edit through create"
        assert_status(client.post(base, json=different), 409)
        assert assert_status(client.get(url), 200) == saved
        edited = update_body(body)
        edited["header"]["comment"] = "Inventory discrepancy"
        edited["lines"] = [deepcopy(body["lines"][1])]
        edited["lines"][0]["quantity"] = "7.000000001"
        changed = assert_status(client.put(url, json=edited), 200)
        assert len(changed["lines"]) == 1
        assert changed["lines"][0]["id"] == saved["lines"][0]["id"]
        assert changed["lines"][0]["created_at"] == saved["lines"][0]["created_at"]
        for field in ["id", "author_id", "auto_number", "number", "created_at", "status"]:
            assert changed["header"][field] == saved["header"][field]
        assert Decimal(changed["lines"][0]["quantity"]) == Decimal("7.000000001")
        assert assert_status(client.put(url, json=edited), 200) == changed
        with session_factory() as session, _queries(session.get_bind()) as queries:
            page = assert_status(client.get(base, params={"limit": 1, "offset": 0}), 200)
        assert len(page["items"]) == 1 and page["total"] == 5
        assert all("lines" not in header for header in page["items"])
        assert not any("_lines" in query for query in queries)
        filtered = assert_status(client.get(base, params={"q": changed["header"]["number"]}), 200)
        assert any(item["id"] == document_id for item in filtered["items"])
        assert assert_status(client.get(base, params={"offset": 100}), 200) == {
            "items": [],
            "total": 5,
        }
        edited["lines"] = []
        assert assert_status(client.put(url, json=edited), 200)["lines"] == []
        generated = body_for(kind, references)
        del generated["header"]["id"]
        del generated["lines"][0]["id"]
        result = assert_status(client.post(base, json=generated), 201)
        assert UUID(result["header"]["id"]) and UUID(result["lines"][0]["id"])
        assert result["header"]["number"] != changed["header"]["number"]
        assert_status(client.get(f"{base}/{uuid4()}"), 404)
        assert_status(client.put(f"{base}/{uuid4()}", json=edited), 404)
        assert_status(client.get(f"{base}/invalid-uuid"), 422)
        assert_status(client.delete(url), 405)
        assert_status(client.post(url + "/post"), 404)
        assert_status(client.post(url + "/unpost"), 404)


def test_document_http_permissions_scopes_and_server_owned_fields(client, session_factory):
    references = setup(session_factory)
    warehouses = references[0]
    for kind, seed_id in [("receipt", 100), ("write_off", 200)]:
        base = base_url(kind)
        body = body_for(kind, references)
        permitted = replace(
            actor(
                Permission.READ,
                Permission.CREATE_DOCUMENT,
                Permission.EDIT_DOCUMENT,
                warehouse=warehouses[0],
            ),
            user_id=AUTHOR_ID,
        )
        set_actor(client, permitted)
        page = assert_status(client.get(base, params={"limit": 1}), 200)
        assert page["total"] == 2 and len(page["items"]) == 1
        assert page["items"][0]["warehouse_id"] == str(warehouses[0])
        assert assert_status(client.get(base, params={"status": "POSTED"}), 200)["total"] == 1
        bounded = assert_status(
            client.get(
                base,
                params={
                    "date_from": "2026-10-22T14:00:00+02:00",
                    "date_to": "2026-10-22T12:00:00Z",
                },
            ),
            200,
        )
        assert bounded["total"] == 1 and bounded["items"][0]["status"] == "POSTED"
        midnight = assert_status(client.get(base, params={"date_to": "2026-10-22"}), 200)
        assert midnight["total"] == 1 and midnight["items"][0]["id"] == str(UUID(int=seed_id))
        next_page = assert_status(client.get(base, params={"limit": 1, "offset": 1}), 200)
        assert next_page["total"] == 2 and next_page["items"][0]["id"] != page["items"][0]["id"]
        assert assert_status(client.get(base, params={"q": "_"}), 200)["total"] == 1
        assert assert_status(
            client.get(base, params={"warehouse_id": str(warehouses[1])}), 200
        ) == {"items": [], "total": 0}
        # An unrecognized client scope parameter cannot widen the server-derived scope.
        assert (
            assert_status(
                client.get(base, params={"allowed_warehouse_ids": str(warehouses[1])}), 200
            )["total"]
            == 2
        )
        assert_status(client.get(f"{base}/{UUID(int=seed_id + 2)}"), 403)
        assert_status(client.get(f"{base}/{UUID(int=seed_id)}"), 200)
        assert_status(client.put(f"{base}/{UUID(int=seed_id + 2)}", json=update_body(body)), 403)
        outside = deepcopy(body)
        outside["header"]["warehouse_id"] = str(warehouses[1])
        assert_status(client.post(base, json=outside), 403)
        assert_status(client.put(f"{base}/{UUID(int=seed_id)}", json=update_body(outside)), 403)
        for field, value in [
            ("author_id", str(uuid4())),
            ("status", "POSTED"),
            ("number", "MANUAL"),
            ("auto_number", 777),
            ("created_at", "2020-01-01T00:00:00Z"),
            ("updated_at", "2020-01-01T00:00:00Z"),
        ]:
            forged = deepcopy(body)
            forged["header"][field] = value
            assert_status(client.post(base, json=forged), 422)
            forged = update_body(forged)
            assert_status(client.put(f"{base}/{UUID(int=seed_id)}", json=forged), 422)
        creator = replace(
            actor(Permission.CREATE_DOCUMENT, warehouse=warehouses[0]), user_id=AUTHOR_ID
        )
        set_actor(client, creator)
        created = assert_status(client.post(base, json=body), 201)
        assert_status(client.get(base), 403)
        assert_status(client.get(f"{base}/{created['header']['id']}"), 403)
        assert_status(client.put(f"{base}/{created['header']['id']}", json=update_body(body)), 403)
        readonly = replace(actor(Permission.READ, warehouse=warehouses[0]), user_id=AUTHOR_ID)
        set_actor(client, readonly)
        assert_status(client.post(base, json=body), 403)
        assert_status(client.put(f"{base}/{created['header']['id']}", json=update_body(body)), 403)
        for state in [UserStatus.SUSPENDED, UserStatus.PENDING_APPROVAL]:
            inactive = replace(permitted, status=state)
            set_actor(client, inactive)
            assert_status(client.get(base), 403)
            assert_status(client.get(f"{base}/{created['header']['id']}"), 403)
            assert_status(client.post(base, json=body), 403)
            assert_status(
                client.put(f"{base}/{created['header']['id']}", json=update_body(body)), 403
            )


def test_document_http_validation_date_lock_posted_immutability_and_atomicity(
    client, session_factory
):
    references = setup(session_factory)
    for kind, model, line_model, seed_id in [
        ("receipt", StockReceiptModel, StockReceiptLineModel, 100),
        ("write_off", StockWriteOffModel, StockWriteOffLineModel, 200),
    ]:
        base = base_url(kind)
        body = body_for(kind, references)
        for query in [
            {"limit": 0},
            {"limit": 101},
            {"offset": -1},
            {"status": "INVALID"},
            {"warehouse_id": "bad"},
            {"date_from": "bad"},
            {"date_from": "2026-10-23T00:00:00Z", "date_to": "2026-10-22T00:00:00Z"},
        ]:
            assert_status(client.get(base, params=query), 422)
        for field in ["warehouse_id", "document_date"]:
            missing = deepcopy(body)
            del missing["header"][field]
            assert_status(client.post(base, json=missing), 422)
        for field, value in [
            ("quantity", "0"),
            ("quantity", "0.0000000001"),
            ("quantity", "1000000000000000"),
            ("line_number", True),
        ]:
            invalid = deepcopy(body)
            invalid["lines"][0][field] = value
            assert_status(client.post(base, json=invalid), 422)
        incomplete = update_body(body)
        del incomplete["lines"]
        assert_status(client.put(f"{base}/{UUID(int=seed_id)}", json=incomplete), 422)
        for section, field in [
            ("header", "warehouse_id"),
            ("line", "product_id"),
            ("line", "unit_id"),
        ]:
            invalid = deepcopy(body)
            (invalid["header"] if section == "header" else invalid["lines"][0])[field] = str(
                uuid4()
            )
            assert_status(client.post(base, json=invalid), 404)
        if kind == "write_off":
            missing = deepcopy(body)
            missing["header"]["reason_id"] = str(uuid4())
            assert_status(client.post(base, json=missing), 404)
        for duplicate in ["product_id", "line_number", "id"]:
            invalid = deepcopy(body)
            other = deepcopy(invalid["lines"][0])
            other.update(id=str(uuid4()), product_id=str(references[1][1]), line_number=2)
            other[duplicate] = invalid["lines"][0][duplicate]
            invalid["lines"].append(other)
            assert_status(client.post(base, json=invalid), 422)
        for ref_model, ref_id, fields in [
            (WarehouseModel, references[0][0], {"address_storage_enabled": True}),
            (ProductModel, references[1][0], {"active": False}),
        ]:
            with session_factory.begin() as session:
                session.execute(
                    update(ref_model).where(ref_model.id == str(ref_id)).values(**fields)
                )
            assert_status(client.post(base, json=body), 422)
            with session_factory.begin() as session:
                session.execute(
                    update(ref_model)
                    .where(ref_model.id == str(ref_id))
                    .values(**{key: not value for key, value in fields.items()})
                )
        if kind == "write_off":
            with session_factory.begin() as session:
                session.execute(
                    update(AdjustmentReasonModel)
                    .where(AdjustmentReasonModel.id == str(references[3]))
                    .values(active=False)
                )
            assert_status(client.post(base, json=body), 422)
            with session_factory.begin() as session:
                session.execute(
                    update(AdjustmentReasonModel)
                    .where(AdjustmentReasonModel.id == str(references[3]))
                    .values(active=True)
                )
        posted_url = f"{base}/{UUID(int=seed_id + 1)}"
        original = assert_status(client.get(posted_url), 200)
        assert_status(client.put(posted_url, json=update_body(body)), 409)
        assert assert_status(client.get(posted_url), 200) == original
        # Failure after the new header and number reservation were flushed must roll back both.
        with session_factory() as session:
            foreign_line = session.scalar(select(line_model.id).limit(1))
        invalid = deepcopy(body)
        invalid["lines"][0]["id"] = foreign_line
        assert_status(client.post(base, json=invalid), 409)
        with session_factory() as session:
            assert session.get(model, body["header"]["id"]) is None
            assert session.scalar(select(func.count()).select_from(IssuedDocumentNumberModel)) == 0
        with session_factory.begin() as session:
            session.execute(
                update(AccountingSettingsModel).values(
                    changes_locked_through=NOW.date(), accounting_timezone="America/New_York"
                )
            )
        locked = deepcopy(body)
        locked["header"]["document_date"] = "2026-10-23T00:30:00Z"  # Still Oct 22 locally.
        assert_status(client.post(base, json=locked), 422)
        moved = update_body(body)
        moved["header"]["document_date"] = "2026-10-24T12:00:00Z"
        assert_status(client.put(f"{base}/{UUID(int=seed_id)}", json=moved), 422)
        with session_factory.begin() as session:
            session.execute(update(AccountingSettingsModel).values(changes_locked_through=None))
