from datetime import UTC, date, datetime, timedelta, timezone
from uuid import uuid4

import pytest

from warehouse_erp.documents.domain.validation import (
    DocumentSavePolicy,
    ProductReference,
    WarehouseReference,
)
from warehouse_erp.inventory.domain.policies import TrackingMode, WarehouseInventoryPolicy
from warehouse_erp.shared.errors import ValidationError


@pytest.mark.parametrize(
    "value",
    [
        datetime(2026, 10, 21, 0, 30, tzinfo=UTC),
        datetime(2026, 10, 21, 0, 30),
        datetime(2026, 10, 21, 2, 30, tzinfo=timezone(timedelta(hours=2))),
    ],
)
def test_date_lock_uses_enterprise_calendar_day_and_includes_boundary(value):
    policy = DocumentSavePolicy("America/New_York", date(2026, 10, 20))
    with pytest.raises(ValidationError, match="locked period"):
        policy.validate_date(value)
    policy.validate_date(datetime(2026, 10, 21, 12, tzinfo=UTC))
    DocumentSavePolicy("UTC", None).validate_date(value)


def test_expiry_product_requires_batch_warehouse_even_for_a_draft():
    unit_id = uuid4()
    product = ProductReference(uuid4(), True, unit_id, True)
    warehouse = WarehouseReference(uuid4(), True, False, WarehouseInventoryPolicy())
    with pytest.raises(ValidationError, match="BATCH"):
        product.validate_line(unit_id, warehouse)
    product.validate_line(
        unit_id,
        WarehouseReference(
            warehouse.id, True, False, WarehouseInventoryPolicy(tracking_mode=TrackingMode.BATCH)
        ),
    )
