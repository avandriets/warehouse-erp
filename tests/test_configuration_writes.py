from unittest.mock import Mock
from uuid import uuid4

from warehouse_erp.configuration.api.schemas import AdjustmentReasonUpdate
from warehouse_erp.configuration.application.service import ConfigurationService
from warehouse_erp.configuration.domain.entities import AdjustmentReason
from warehouse_erp.settings.api.schemas import ValueUpsert
from warehouse_erp.settings.domain.entities import SettingScope


def test_directory_partial_updates_need_no_client_version_and_last_save_wins():
    item = AdjustmentReason(code="DAMAGE", name="Original")
    records = {item.id: item}
    uow = Mock()
    uow.records.get.side_effect = lambda kind, item_id: records.get(item_id)
    uow.records.save.side_effect = lambda kind, saved: records.update({saved.id: saved})
    service = ConfigurationService(uow)
    actor = uuid4()
    first = service.update(
        "adjustment-reasons",
        item.id,
        AdjustmentReasonUpdate(name="First", operation="WRITE_OFF").model_dump(exclude_unset=True),
        actor,
    )
    last = service.update(
        "adjustment-reasons",
        item.id,
        AdjustmentReasonUpdate(name="Last").model_dump(exclude_unset=True),
        actor,
    )
    assert first.name == "First"
    assert last.name == "Last"
    assert last.operation == "WRITE_OFF"
    assert last.version == 3
    assert last.code == item.code
    assert uow.records.audit.call_count == 2
    assert uow.commit.call_count == 2


def test_setting_upsert_payload_contains_only_scope_and_value():
    payload = ValueUpsert(scope_type=SettingScope.GLOBAL, value=True)
    assert payload.model_dump() == {
        "scope_type": SettingScope.GLOBAL,
        "scope_id": None,
        "value": True,
    }


def test_import_updates_existing_record_without_revision_preconditions():
    item = AdjustmentReason(code="DAMAGE", name="Original")
    uow = Mock()
    uow.records.get.return_value = item
    uow.records.similar.return_value = []
    result = ConfigurationService(uow).import_records(
        "adjustment-reasons",
        [{"row": 1, "id": item.id, "values": {"code": item.code, "name": "Imported"}}],
        uuid4(),
        dry_run=False,
        errors=[],
    )
    assert result["applied"] is True
    saved = uow.records.save.call_args.args[1]
    assert saved.id == item.id
    assert saved.code == item.code
    assert saved.name == "Imported"
    uow.records.add.assert_not_called()
    uow.records.audit.assert_called_once()
    uow.commit.assert_called_once()
