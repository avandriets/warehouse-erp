from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from test_document_api_schemas import payload

from warehouse_erp.database import get_db_session
from warehouse_erp.identity.api.dependencies import get_access_token_verifier
from warehouse_erp.main import create_app


@pytest.mark.parametrize("kind", ["receipt", "write_off"])
@pytest.mark.parametrize("operation", ["create", "update", "get", "list"])
def test_every_document_operation_requires_bearer_authentication(kind, operation):
    app = create_app()

    def unbound_session():
        # No database is needed: any accidental query would fail the test.
        with Session() as session:
            yield session

    app.dependency_overrides[get_db_session] = unbound_session
    app.dependency_overrides[get_access_token_verifier] = lambda: None
    base = "/api/documents/" + ("stock-receipts" if kind == "receipt" else "stock-write-offs")
    body = payload(kind)
    with TestClient(app) as client:
        if operation == "create":
            response = client.post(base, json=body)
        elif operation == "update":
            del body["header"]["id"]
            response = client.put(f"{base}/{uuid4()}", json=body)
        else:
            response = client.get(base if operation == "list" else f"{base}/{uuid4()}")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
