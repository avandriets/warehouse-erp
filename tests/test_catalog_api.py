from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient


def _create_foundation(client: TestClient) -> tuple[dict, dict]:
    category_response = client.post(
        "/api/catalog/categories",
        json={"code": "tobacco", "name": "Tobacco"},
    )
    assert category_response.status_code == 201

    unit_response = client.post(
        "/api/catalog/units",
        json={
            "code": "pack",
            "name": "Pack",
            "symbol": "pack",
            "dimension": "COUNT",
            "precision": 0,
        },
    )
    assert unit_response.status_code == 201
    return category_response.json(), unit_response.json()


def test_catalog_flow_creates_product_with_expiry_requirement(client: TestClient) -> None:
    category, unit = _create_foundation(client)

    response = client.post(
        "/api/catalog/products",
        json={
            "code": "mlb-red-20",
            "name": "Marlboro Red 20",
            "category_id": category["id"],
            "storage_unit_id": unit["id"],
            "brand": "Marlboro",
            "attributes": {"pack_size": 20},
            "policy": {
                "batch_expiry_required": True,
            },
        },
    )

    assert response.status_code == 201
    product = response.json()
    assert product["code"] == "MLB-RED-20"
    assert product["storage_unit_id"] == unit["id"]
    assert product["policy"] == {"batch_expiry_required": True}

    listed = client.get(f"/api/catalog/products?category_id={category['id']}")
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["items"]] == [product["id"]]

    fetched = client.get(f"/api/catalog/products/{product['id']}")
    assert fetched.status_code == 200
    assert fetched.json() == product


def test_category_tree_supports_roots_children_and_cycle_protection(
    client: TestClient,
) -> None:
    root = client.post(
        "/api/catalog/categories",
        json={"code": "raw", "name": "Raw materials"},
    ).json()
    child_response = client.post(
        "/api/catalog/categories",
        json={"code": "wood", "name": "Wood", "parent_id": root["id"]},
    )
    assert child_response.status_code == 201
    child = child_response.json()

    roots = client.get("/api/catalog/categories?root_only=true")
    children = client.get(f"/api/catalog/categories?parent_id={root['id']}")
    assert [category["id"] for category in roots.json()["items"]] == [root["id"]]
    assert [category["id"] for category in children.json()["items"]] == [child["id"]]

    cycle = client.patch(
        f"/api/catalog/categories/{root['id']}",
        json={"parent_id": child["id"]},
    )
    assert cycle.status_code == 422
    assert "cycle" in cycle.json()["detail"]


def test_duplicate_codes_return_conflict(client: TestClient) -> None:
    payload = {"code": "food", "name": "Food"}
    assert client.post("/api/catalog/categories", json=payload).status_code == 201
    response = client.post("/api/catalog/categories", json=payload)
    assert response.status_code == 409


def test_invalid_fefo_policy_returns_domain_validation_error(client: TestClient) -> None:
    category, unit = _create_foundation(client)

    response = client.post(
        "/api/catalog/products",
        json={
            "code": "INVALID-FEFO",
            "name": "Invalid FEFO product",
            "category_id": category["id"],
            "storage_unit_id": unit["id"],
            "policy": {"tracking_mode": "NONE", "issue_strategy": "FEFO"},
        },
    )

    assert response.status_code == 422
    assert any(item["type"] == "extra_forbidden" for item in response.json()["detail"])


def test_inactive_category_is_rejected_for_new_product(client: TestClient) -> None:
    category, unit = _create_foundation(client)
    updated = client.patch(
        f"/api/catalog/categories/{category['id']}",
        json={"name": "Tobacco products", "active": False},
    )
    assert updated.status_code == 200

    product = client.post(
        "/api/catalog/products",
        json={
            "code": "NEW-PRODUCT",
            "name": "New product",
            "category_id": category["id"],
            "storage_unit_id": unit["id"],
        },
    )
    assert product.status_code == 422
    assert product.json()["detail"] == "Category is inactive"


def test_missing_catalog_entity_returns_not_found(client: TestClient) -> None:
    response = client.get("/api/catalog/products/00000000-0000-0000-0000-000000000001")
    assert response.status_code == 404


def test_nested_packages_convert_to_storage_and_reject_cycles(client: TestClient) -> None:
    category, unit = _create_foundation(client)
    package_unit = client.post(
        "/api/catalog/units",
        json={
            "code": "box",
            "name": "Box",
            "symbol": "box",
            "dimension": "COUNT",
            "precision": 0,
        },
    ).json()
    package_set = client.post(
        "/api/catalog/package-sets",
        json={
            "code": "fasteners",
            "name": "Fastener packaging",
            "kind": "SHARED",
        },
    )
    assert package_set.status_code == 201
    set_id = package_set.json()["id"]
    pack = client.post(
        f"/api/catalog/package-sets/{set_id}/packages",
        json={
            "code": "bag",
            "name": "Bag",
            "unit_id": package_unit["id"],
            "contains_unit_id": unit["id"],
            "contains_quantity": "20",
        },
    )
    assert pack.status_code == 201, pack.text
    fractional_pack = client.post(
        f"/api/catalog/package-sets/{set_id}/packages",
        json={
            "code": "fraction",
            "name": "Fractional bag",
            "unit_id": package_unit["id"],
            "contains_unit_id": unit["id"],
            "contains_quantity": "0.5",
        },
    )
    assert fractional_pack.status_code == 422
    box = client.post(
        f"/api/catalog/package-sets/{set_id}/packages",
        json={
            "code": "box",
            "name": "Box",
            "unit_id": package_unit["id"],
            "contains_package_id": pack.json()["id"],
            "contains_quantity": "10",
        },
    )
    assert box.status_code == 201, box.text
    product = client.post(
        "/api/catalog/products",
        json={
            "code": "bolt",
            "name": "Bolt",
            "category_id": category["id"],
            "storage_unit_id": unit["id"],
            "package_set_id": set_id,
        },
    )
    assert product.status_code == 201, product.text
    product_id = product.json()["id"]
    conversion = client.post(
        f"/api/catalog/products/{product_id}/convert",
        json={
            "quantity": "2",
            "package_id": box.json()["id"],
        },
    )
    assert conversion.status_code == 200, conversion.text
    assert Decimal(conversion.json()["storage_quantity"]) == 400
    assert Decimal(conversion.json()["factor"]) == 200
    cycle = client.patch(
        f"/api/catalog/packages/{pack.json()['id']}",
        json={
            "contains_package_id": box.json()["id"],
        },
    )
    assert cycle.status_code == 422
    assert "cycle" in cycle.json()["detail"]
    unchanged = client.post(
        f"/api/catalog/products/{product_id}/convert",
        json={
            "quantity": "1",
            "package_id": box.json()["id"],
        },
    )
    assert Decimal(unchanged.json()["storage_quantity"]) == 200


def test_measurement_mode_precision_and_product_barcodes(client: TestClient) -> None:
    category, unit = _create_foundation(client)
    kg = client.post(
        "/api/catalog/units",
        json={
            "code": "kg",
            "name": "Kilogram",
            "symbol": "kg",
            "dimension": "MASS",
            "precision": 3,
            "classifier_code": "166",
        },
    )
    assert kg.status_code == 201
    product = client.post(
        "/api/catalog/products",
        json={
            "code": "pipe",
            "name": "Pipe",
            "category_id": category["id"],
            "storage_unit_id": unit["id"],
        },
    ).json()
    item = client.post(
        f"/api/catalog/products/{product['id']}/measurements",
        json={
            "unit_id": kg.json()["id"],
            "storage_quantity": "1",
            "measured_quantity": "2.5",
            "use": "REFERENCE_ONLY",
            "is_report_unit": True,
        },
    )
    assert item.status_code == 201, item.text
    payload = {"quantity": "5", "measurement_id": item.json()["id"]}
    blocked = client.post(f"/api/catalog/products/{product['id']}/convert", json=payload)
    assert blocked.status_code == 422
    enabled = client.patch(
        f"/api/catalog/products/{product['id']}/measurements/{item.json()['id']}",
        json={"use": "DOCUMENT"},
    )
    assert enabled.status_code == 200, enabled.text
    result = client.post(f"/api/catalog/products/{product['id']}/convert", json=payload)
    assert Decimal(result.json()["storage_quantity"]) == 2
    fractional = client.post(
        f"/api/catalog/products/{product['id']}/convert",
        json={
            "quantity": "1",
            "measurement_id": item.json()["id"],
        },
    )
    assert fractional.status_code == 422
    barcode = client.post(
        f"/api/catalog/products/{product['id']}/barcodes",
        json={
            "value": " 1234567890 ",
        },
    )
    assert barcode.status_code == 201, barcode.text
    assert barcode.json()["value"] == "1234567890"
    duplicate = client.post(
        f"/api/catalog/products/{product['id']}/barcodes",
        json={
            "value": "1234567890",
        },
    )
    assert duplicate.status_code == 409
    changed_unit = client.patch(
        f"/api/catalog/products/{product['id']}",
        json={
            "storage_unit_id": kg.json()["id"],
        },
    )
    assert changed_unit.status_code == 422


def test_incompatible_package_set_and_individual_ownership(client: TestClient) -> None:
    category, unit = _create_foundation(client)
    kg = client.post(
        "/api/catalog/units",
        json={
            "code": "kg",
            "name": "Kilogram",
            "symbol": "kg",
            "dimension": "MASS",
        },
    ).json()
    box = client.post(
        "/api/catalog/units",
        json={
            "code": "box",
            "name": "Box",
            "symbol": "box",
            "dimension": "COUNT",
            "precision": 0,
        },
    ).json()
    set_id = client.post(
        "/api/catalog/package-sets",
        json={
            "code": "private",
            "name": "Private",
            "kind": "INDIVIDUAL",
        },
    ).json()["id"]
    package = client.post(
        f"/api/catalog/package-sets/{set_id}/packages",
        json={
            "code": "case",
            "name": "Case",
            "unit_id": box["id"],
            "contains_unit_id": unit["id"],
            "contains_quantity": "12",
        },
    )
    assert package.status_code == 201
    wrong = client.post(
        "/api/catalog/products",
        json={
            "code": "wrong",
            "name": "Wrong",
            "category_id": category["id"],
            "storage_unit_id": kg["id"],
            "package_set_id": set_id,
        },
    )
    assert wrong.status_code == 422
    first = client.post(
        "/api/catalog/products",
        json={
            "code": "first",
            "name": "First",
            "category_id": category["id"],
            "storage_unit_id": unit["id"],
            "package_set_id": set_id,
        },
    )
    assert first.status_code == 201
    second = client.post(
        "/api/catalog/products",
        json={
            "code": "second",
            "name": "Second",
            "category_id": category["id"],
            "storage_unit_id": unit["id"],
            "package_set_id": set_id,
        },
    )
    assert second.status_code == 409


def test_global_unit_conversion_and_classifier_uniqueness(client: TestClient) -> None:
    kg = client.post(
        "/api/catalog/units",
        json={
            "code": "KG",
            "name": "Kilogram",
            "symbol": "kg",
            "dimension": "MASS",
            "precision": 3,
            "classifier_code": "166",
        },
    )
    assert kg.status_code == 201
    gram = client.post(
        "/api/catalog/units",
        json={
            "code": "G",
            "name": "Gram",
            "symbol": "g",
            "dimension": "MASS",
            "precision": 0,
            "base_unit_id": kg.json()["id"],
            "factor_to_base": "0.001",
        },
    )
    assert gram.status_code == 201, gram.text
    result = client.post(
        "/api/catalog/units/convert",
        json={
            "quantity": "1.25",
            "from_unit_id": kg.json()["id"],
            "to_unit_id": gram.json()["id"],
        },
    )
    assert result.status_code == 200, result.text
    assert Decimal(result.json()["quantity"]) == 1250
    invalid_base = client.post(
        "/api/catalog/units",
        json={
            "code": "M",
            "name": "Meter",
            "symbol": "m",
            "dimension": "LENGTH",
            "base_unit_id": kg.json()["id"],
            "factor_to_base": "1",
        },
    )
    assert invalid_base.status_code == 422
    duplicate_classifier = client.post(
        "/api/catalog/units",
        json={
            "code": "KG2",
            "name": "Kilogram duplicate",
            "symbol": "kg",
            "dimension": "MASS",
            "classifier_code": "166",
        },
    )
    assert duplicate_classifier.status_code == 409


def test_legacy_unit_can_be_classified_only_once(client: TestClient) -> None:
    unit = client.post(
        "/api/catalog/units",
        json={
            "code": "legacy",
            "name": "Legacy",
            "symbol": "legacy",
            "dimension": "OTHER",
        },
    ).json()
    updated = client.patch(f"/api/catalog/units/{unit['id']}", json={"dimension": "COUNT"})
    assert updated.status_code == 200
    rejected = client.patch(f"/api/catalog/units/{unit['id']}", json={"dimension": "MASS"})
    assert rejected.status_code == 422


def test_categories_search_pagination_parent_selection_and_nullable_description(client):
    path = "/api/catalog/categories"

    def create(code, name, parent_id=None, description=None):
        response = client.post(
            path,
            json={"code": code, "name": name, "parent_id": parent_id, "description": description},
        )
        assert response.status_code == 201, response.text
        return response.json()

    root = create("ROOT", "Root", description="Old description")
    child = create("CHILD", "Child", root["id"])
    grandchild = create("GRAND", "Grandchild", child["id"])
    other = create("OTHER", "Other")
    root["parent"] = None
    other["parent"] = None
    child["parent"] = {key: root[key] for key in ("id", "code", "name", "active")}
    grandchild["parent"] = {key: child[key] for key in ("id", "code", "name", "active")}
    assert client.get(path, params={"q": "child", "limit": 1}).json() == {
        "items": [child],
        "total": 2,
    }
    assert client.get(path, params={"q": "child", "offset": 1, "limit": 1}).json() == {
        "items": [grandchild],
        "total": 2,
    }
    assert client.get(path, params={"parent_id": root["id"]}).json() == {
        "items": [child],
        "total": 1,
        "ancestors": [{key: root[key] for key in ("id", "code", "name", "active")}],
    }
    assert client.get(path, params={"exclude_subtree_id": root["id"], "active": True}).json() == {
        "items": [other],
        "total": 1,
    }
    assert client.get(path, params={"q": "no-match"}).json() == {"items": [], "total": 0}
    assert (
        client.patch(path + "/" + root["id"], json={"description": None}).json()["description"]
        is None
    )
    assert client.patch(path + "/" + root["id"], json={"code": "RENAMED"}).status_code == 422
    client.patch(path + "/" + root["id"], json={"active": False})
    active_children = client.get(path, params={"parent_id": root["id"], "active": True}).json()
    assert active_children["items"][0]["parent"] == {
        "id": root["id"],
        "code": "ROOT",
        "name": "Root",
        "active": False,
    }
    renamed = client.patch(path + "/" + root["id"], json={"name": "Renamed parent"})
    assert renamed.status_code == 200
    # The parent need not match the child's search or be on the same page.
    searched = client.get(path, params={"q": "CHILD", "limit": 1, "active": True}).json()
    assert searched["items"][0]["parent"]["name"] == "Renamed parent"
    # Keeping a historical archived parent must not prevent editing a child.
    assert (
        client.patch(
            path + "/" + child["id"], json={"name": "Changed", "parent_id": root["id"]}
        ).status_code
        == 200
    )
    assert client.get(path, params={"root_only": True, "active": True}).json() == {
        "items": [other],
        "total": 1,
    }
    detached = client.patch(path + "/" + child["id"], json={"parent_id": None})
    assert detached.status_code == 200
    assert detached.json()["parent_id"] is None


def test_category_breadcrumb_path_from_root_handles_empty_filtered_pages_and_moves(client):
    path = "/api/catalog/categories"
    root = client.post(path, json={"code": "ROOT", "name": "Root"}).json()
    child = client.post(
        path, json={"code": "CHILD", "name": "Child", "parent_id": root["id"]}
    ).json()
    leaf = client.post(path, json={"code": "LEAF", "name": "Leaf", "parent_id": child["id"]}).json()
    client.patch(path + "/" + root["id"], json={"active": False, "name": "Renamed root"})
    page = client.get(
        path, params={"parent_id": leaf["id"], "q": "no-match", "active": True, "offset": 50}
    ).json()
    assert page["items"] == []
    assert page["total"] == 0
    assert [item["id"] for item in page["ancestors"]] == [root["id"], child["id"], leaf["id"]]
    assert page["ancestors"][0]["name"] == "Renamed root"
    assert page["ancestors"][0]["active"] is False
    client.patch(path + "/" + child["id"], json={"parent_id": None})
    moved = client.get(path, params={"parent_id": leaf["id"]}).json()
    assert [item["id"] for item in moved["ancestors"]] == [child["id"], leaf["id"]]
    assert client.get(path, params={"parent_id": str(uuid4())}).status_code == 404


def test_units_paginated_search_base_filters_and_immutable_conversion(client):
    path = "/api/catalog/units"
    kg = client.post(
        path,
        json={
            "code": "KG",
            "name": "Kilogram",
            "symbol": "kg",
            "dimension": "MASS",
            "classifier_code": "166",
        },
    ).json()
    gram = client.post(
        path,
        json={
            "code": "G",
            "name": "Gram",
            "symbol": "g",
            "dimension": "MASS",
            "base_unit_id": kg["id"],
            "factor_to_base": "0.001",
        },
    ).json()
    pcs = client.post(
        path, json={"code": "PCS", "name": "Pieces", "symbol": "pcs", "dimension": "COUNT"}
    ).json()
    mass = client.get(path, params={"dimension": "MASS", "limit": 1}).json()
    assert mass["total"] == 2
    assert mass["items"][0]["id"] == gram["id"]
    assert mass["items"][0]["factor_to_base"] == "0.001000000"
    assert mass["items"][0]["base_unit"]["name"] == "Kilogram"
    assert (
        client.get(path, params={"dimension": "MASS", "offset": 1, "limit": 1}).json()["items"][0][
            "id"
        ]
        == kg["id"]
    )
    bases = client.get(path, params={"dimension": "MASS", "root_only": True, "active": True}).json()
    assert [item["id"] for item in bases["items"]] == [kg["id"]]
    assert bases["total"] == 1
    for term in ("KG", "Kilogram", "kg", "166"):
        assert client.get(path, params={"q": term}).json()["total"] == 1
    assert client.get(path, params={"q": "no-match"}).json() == {"items": [], "total": 0}
    assert (
        client.patch(path + "/" + gram["id"], json={"base_unit_id": pcs["id"]}).status_code == 422
    )
    assert client.patch(path + "/" + gram["id"], json={"factor_to_base": "1"}).status_code == 422
    assert client.patch(path + "/" + gram["id"], json={"code": "NEW"}).status_code == 422
    assert (
        client.patch(path + "/" + kg["id"], json={"classifier_code": None}).json()[
            "classifier_code"
        ]
        is None
    )
    client.patch(path + "/" + kg["id"], json={"active": False})
    active = client.get(path, params={"dimension": "MASS", "active": True}).json()
    assert active["total"] == 1
    assert active["items"][0]["base_unit"]["active"] is False


def test_product_page_search_counts_and_reference_summaries(client):
    category, unit = _create_foundation(client)
    products = []
    for index in range(3):
        response = client.post(
            "/api/catalog/products",
            json={
                "code": f"product-{index}",
                "name": f"Item {index}",
                "category_id": category["id"],
                "storage_unit_id": unit["id"],
            },
        )
        assert response.status_code == 201
        products.append(response.json())
    assert (
        client.patch(
            f"/api/catalog/products/{products[2]['id']}", json={"active": False}
        ).status_code
        == 200
    )
    page = client.get(
        "/api/catalog/products", params={"active": True, "limit": 1, "offset": 1}
    ).json()
    assert page["total"] == 2
    assert len(page["items"]) == 1
    assert page["items"][0]["category"]["name"] == category["name"]
    assert page["items"][0]["storage_unit"]["symbol"] == unit["symbol"]
    assert client.get("/api/catalog/products", params={"q": "product-0"}).json()["total"] == 1
    assert (
        client.get(
            "/api/catalog/products", params={"q": "Item", "category_id": str(uuid4())}
        ).json()["total"]
        == 0
    )
    barcode = client.post(
        f"/api/catalog/products/{products[0]['id']}/barcodes", json={"value": "1234567890123"}
    ).json()
    assert client.get("/api/catalog/products", params={"q": "1234567890123"}).json()["total"] == 1
    client.patch(
        f"/api/catalog/products/{products[0]['id']}/barcodes/{barcode['id']}",
        json={"active": False},
    )
    assert client.get("/api/catalog/products", params={"q": "1234567890123"}).json()["total"] == 0
    assert client.get("/api/catalog/products", params={"q": "product-%"}).json()["total"] == 0
    assert client.get("/api/catalog/products", params={"offset": 10}).json() == {
        "items": [],
        "total": 3,
    }


def test_package_set_selector_search_is_bounded_and_escapes_wildcards(client):
    for code, name in [("boxes", "Boxes"), ("bottles", "Bottles")]:
        assert (
            client.post("/api/catalog/package-sets", json={"code": code, "name": name}).status_code
            == 201
        )
    assert [
        item["code"]
        for item in client.get(
            "/api/catalog/package-sets", params={"q": "boxes", "active": True, "limit": 25}
        ).json()
    ] == ["BOXES"]
    assert client.get("/api/catalog/package-sets", params={"q": "%"}).json() == []


def test_barcode_edit_value_uniqueness_package_clear_and_product_ownership(client):
    category, unit = _create_foundation(client)

    def create_product(code):
        return client.post(
            "/api/catalog/products",
            json={
                "code": code,
                "name": code,
                "category_id": category["id"],
                "storage_unit_id": unit["id"],
            },
        ).json()

    product = create_product("barcode-owner")
    other = create_product("other-owner")
    path = f"/api/catalog/products/{product['id']}/barcodes"
    first = client.post(path, json={"value": "123"}).json()
    client.post(path, json={"value": "456"})
    item_path = f"{path}/{first['id']}"
    response = client.patch(item_path, json={"value": " 789 ", "package_id": None})
    assert response.status_code == 200
    assert response.json()["value"] == "789"
    assert response.json()["package_id"] is None
    assert response.json()["active"] is True
    assert client.patch(item_path, json={"value": "456"}).status_code == 409
    assert client.patch(item_path, json={"value": "   "}).status_code == 422
    assert (
        client.patch(
            f"/api/catalog/products/{other['id']}/barcodes/{first['id']}", json={"value": "new"}
        ).status_code
        == 404
    )
    assert client.get(path).json()[0]["product_id"] == product["id"]
    assert client.patch(item_path, json={"active": False}).status_code == 200
    assert client.patch(item_path, json={"value": "990"}).json()["active"] is False
    assert client.patch(item_path, json={"active": True}).status_code == 200
    client.patch(f"/api/catalog/products/{product['id']}", json={"active": False})
    assert client.patch(item_path, json={"value": "991"}).status_code == 422
    assert client.patch(item_path, json={"active": False}).status_code == 200
