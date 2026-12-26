"""Use-case contracts with in-memory ports; MariaDB behavior is tested separately."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from warehouse_erp.documents.application.commands import (
    ReceiptLineInput,
    SaveStockReceipt,
    SaveStockWriteOff,
    WriteOffLineInput,
)
from warehouse_erp.documents.application.service import DocumentsService
from warehouse_erp.documents.domain.base import DocumentStatus
from warehouse_erp.documents.domain.repositories import DocumentFilters
from warehouse_erp.documents.domain.validation import (
    DocumentSavePolicy,
    ProductReference,
    ReasonReference,
    UnitReference,
    WarehouseReference,
)
from warehouse_erp.identity.domain.entities import (
    CurrentUser,
    PermissionGrant,
    ScopeType,
    UserStatus,
)
from warehouse_erp.inventory.domain.policies import WarehouseInventoryPolicy
from warehouse_erp.inventory.permissions import InventoryPermission as Permission
from warehouse_erp.shared.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)

NOW = datetime(2026, 10, 20, 12, tzinfo=UTC)


def actor(*permissions, warehouse=None, status=UserStatus.ACTIVE):
    return CurrentUser(
        user_id=uuid4(),
        subject="test",
        status=status,
        grants=tuple(
            PermissionGrant(
                str(permission),
                uuid4(),
                ScopeType.GLOBAL if warehouse is None else ScopeType.WAREHOUSE,
                warehouse,
            )
            for permission in permissions
        ),
    )


class MemoryRepository:
    def __init__(self):
        self.documents = {}
        self.last_filters = None
        self.write_calls = 0

    def create(self, document):
        if document.header.id in self.documents:
            raise ConflictError("Document exists")
        document = replace(
            document, header=replace(document.header, auto_number=1, number="000001")
        )
        self.save(document)

    def save(self, document):
        self.write_calls += 1
        self.documents[document.header.id] = document

    def get_header_for_update(self, document_id):
        document = self.get(document_id)
        return None if document is None else document.header

    def get(self, document_id):
        return self.documents.get(document_id)

    def list_headers(self, *, filters, limit, offset):
        self.last_filters = filters
        return [
            document.header
            for document in self.documents.values()
            if filters.allowed_warehouse_ids is None
            or document.header.warehouse_id in filters.allowed_warehouse_ids
        ][offset : offset + limit]

    def count_headers(self, *, filters):
        return len(self.list_headers(filters=filters, limit=100, offset=0))


class MemoryReferences:
    def __init__(self, warehouse, product, unit, reason):
        self.policy = DocumentSavePolicy("UTC", None)
        self.warehouse_value = WarehouseReference(
            warehouse, True, False, WarehouseInventoryPolicy()
        )
        self.product_values = {product: ProductReference(product, True, unit, False)}
        self.unit_values = {unit: UnitReference(unit, True)}
        self.reason_value = ReasonReference(reason, True)

    def save_policy(self):
        return self.policy

    def warehouse(self, warehouse_id):
        return self.warehouse_value

    def products(self, ids):
        return {key: value for key, value in self.product_values.items() if key in ids}

    def units(self, ids):
        return {key: value for key, value in self.unit_values.items() if key in ids}

    def reason(self, reason_id):
        return self.reason_value


class MemoryUnitOfWork:
    def __init__(self, references):
        self.receipts, self.write_offs = MemoryRepository(), MemoryRepository()
        self.references = references
        self.commits = self.rollbacks = 0
        self.fail_commit = False

    @contextmanager
    def transaction(self):
        before = (dict(self.receipts.documents), dict(self.write_offs.documents))
        try:
            yield
            if self.fail_commit:
                raise ConflictError("Commit failed")
            self.commits += 1
        except Exception:
            self.receipts.documents, self.write_offs.documents = before
            self.rollbacks += 1
            raise


@pytest.fixture(params=["receipt", "write_off"])
def case(request):
    warehouse, product, unit, reason = [uuid4() for _ in range(4)]
    refs = MemoryReferences(warehouse, product, unit, reason)
    uow = MemoryUnitOfWork(refs)
    service = DocumentsService(uow)
    fields = dict(product_id=product, unit_id=unit, quantity=Decimal("1.25"), line_number=1)
    if request.param == "receipt":
        command = SaveStockReceipt(
            document_date=NOW,
            warehouse_id=warehouse,
            lines=(ReceiptLineInput(price=Decimal("2"), **fields),),
        )
        repository = uow.receipts
    else:
        command = SaveStockWriteOff(
            document_date=NOW,
            warehouse_id=warehouse,
            reason_id=reason,
            lines=(WriteOffLineInput(**fields),),
        )
        repository = uow.write_offs
    return SimpleNamespace(
        kind=request.param,
        command=command,
        service=service,
        refs=refs,
        uow=uow,
        repository=repository,
        create=getattr(service, f"create_{request.param}"),
        update=getattr(service, f"update_{request.param}"),
        get=getattr(service, f"get_{request.param}"),
        list=getattr(service, "list_receipts" if request.param == "receipt" else "list_write_offs"),
    )


def test_create_returns_committed_document_and_update_preserves_author_and_numbers(case):
    creator = actor(Permission.CREATE_DOCUMENT)
    saved = case.create(case.command, creator)
    assert saved.header.author_id == creator.user_id
    assert saved.header.status is DocumentStatus.DRAFT
    assert (saved.header.auto_number, saved.header.number) == (1, "000001")
    assert saved.lines[0].document_id == saved.header.id
    assert case.uow.commits == 1
    editor = actor(Permission.EDIT_DOCUMENT)
    changed = case.update(replace(case.command, comment="Inventory discrepancy"), editor)
    assert changed.header.author_id == creator.user_id
    assert changed.header.number == saved.header.number
    assert changed.header.auto_number == saved.header.auto_number
    assert changed.header.comment == "Inventory discrepancy"
    assert case.uow.commits == 2


@pytest.mark.parametrize("status", [UserStatus.SUSPENDED, UserStatus.PENDING_APPROVAL])
def test_inactive_user_cannot_create_or_read(case, status):
    user = actor(Permission.CREATE_DOCUMENT, Permission.READ, status=status)
    for operation in [
        lambda: case.create(case.command, user),
        lambda: case.get(case.command.id, user),
        lambda: case.list(user),
    ]:
        with pytest.raises(ForbiddenError, match="not active"):
            operation()
    assert case.repository.write_calls == 0


def test_scope_is_checked_for_creation_and_for_both_old_and_new_warehouses(case):
    other_warehouse = uuid4()
    user = actor(Permission.CREATE_DOCUMENT, Permission.EDIT_DOCUMENT, warehouse=other_warehouse)
    with pytest.raises(ForbiddenError):
        case.create(case.command, user)
    case.create(case.command, actor(Permission.CREATE_DOCUMENT))
    # Destination access alone cannot steal a document from another warehouse.
    with pytest.raises(ForbiddenError):
        case.update(replace(case.command, warehouse_id=other_warehouse), user)
    source_only = actor(Permission.EDIT_DOCUMENT, warehouse=case.command.warehouse_id)
    with pytest.raises(ForbiddenError):
        case.update(replace(case.command, warehouse_id=other_warehouse), source_only)
    assert case.repository.write_calls == 1


def test_company_grant_does_not_implicitly_grant_all_warehouses(case):
    user = actor(Permission.CREATE_DOCUMENT, warehouse=case.command.warehouse_id)
    user = replace(user, grants=(replace(user.grants[0], scope_type=ScopeType.COMPANY),))
    with pytest.raises(ForbiddenError):
        case.create(case.command, user)
    assert case.repository.write_calls == 0


def test_create_and_edit_permissions_are_distinct(case):
    with pytest.raises(ForbiddenError):
        case.create(case.command, actor(Permission.EDIT_DOCUMENT))
    case.create(case.command, actor(Permission.CREATE_DOCUMENT))
    with pytest.raises(ForbiddenError):
        case.update(case.command, actor(Permission.CREATE_DOCUMENT))


def test_posted_cannot_be_updated_and_missing_update_is_not_an_upsert(case):
    with pytest.raises(NotFoundError):
        case.update(case.command, actor(Permission.EDIT_DOCUMENT))
    saved = case.create(case.command, actor(Permission.CREATE_DOCUMENT))
    case.repository.documents[saved.header.id] = replace(
        saved, header=replace(saved.header, status=DocumentStatus.POSTED)
    )
    with pytest.raises(ConflictError, match="Unpost"):
        case.update(replace(case.command, comment="Forbidden"), actor(Permission.EDIT_DOCUMENT))
    assert case.repository.write_calls == 1


@pytest.mark.parametrize(
    "field,missing,error",
    [
        ("warehouse", True, NotFoundError),
        ("warehouse", False, ValidationError),
        ("product", True, NotFoundError),
        ("product", False, ValidationError),
        ("unit", True, NotFoundError),
        ("unit", False, ValidationError),
    ],
)
def test_reference_validation_rolls_back_without_writing(case, field, missing, error):
    if field == "warehouse":
        case.refs.warehouse_value = (
            None if missing else replace(case.refs.warehouse_value, active=False)
        )
    elif field == "product":
        key = case.command.lines[0].product_id
        if missing:
            del case.refs.product_values[key]
        else:
            case.refs.product_values[key] = replace(case.refs.product_values[key], active=False)
    else:
        key = case.command.lines[0].unit_id
        if missing:
            del case.refs.unit_values[key]
        else:
            case.refs.unit_values[key] = replace(case.refs.unit_values[key], active=False)
    with pytest.raises(error):
        case.create(case.command, actor(Permission.CREATE_DOCUMENT))
    assert case.uow.rollbacks == 1
    assert case.uow.commits == case.repository.write_calls == 0


def test_address_storage_and_alternative_units_are_rejected(case):
    case.refs.warehouse_value = replace(case.refs.warehouse_value, address_storage_enabled=True)
    with pytest.raises(ValidationError, match="Address-based"):
        case.create(case.command, actor(Permission.CREATE_DOCUMENT))
    case.refs.warehouse_value = replace(case.refs.warehouse_value, address_storage_enabled=False)
    key = case.command.lines[0].product_id
    case.refs.product_values[key] = replace(case.refs.product_values[key], storage_unit_id=uuid4())
    with pytest.raises(ValidationError, match="stock unit"):
        case.create(case.command, actor(Permission.CREATE_DOCUMENT))


def test_old_locked_date_cannot_be_bypassed_by_changing_to_open_date(case):
    saved = case.create(case.command, actor(Permission.CREATE_DOCUMENT))
    case.refs.policy = DocumentSavePolicy("UTC", NOW.date())
    with pytest.raises(ValidationError, match="locked period"):
        case.update(
            replace(case.command, document_date=datetime(2026, 10, 22, tzinfo=UTC)),
            actor(Permission.EDIT_DOCUMENT),
        )
    assert case.repository.get(saved.header.id) == saved


def test_new_locked_date_and_failed_commit_do_not_save(case):
    case.refs.policy = DocumentSavePolicy("UTC", NOW.date())
    with pytest.raises(ValidationError):
        case.create(case.command, actor(Permission.CREATE_DOCUMENT))
    case.refs.policy = DocumentSavePolicy("UTC", None)
    case.uow.fail_commit = True
    with pytest.raises(ConflictError, match="Commit failed"):
        case.create(case.command, actor(Permission.CREATE_DOCUMENT))
    assert case.repository.get(case.command.id) is None
    assert case.uow.commits == 0
    assert case.uow.rollbacks == 2


def test_read_checks_scope_but_does_not_revalidate_archived_references(case):
    saved = case.create(case.command, actor(Permission.CREATE_DOCUMENT))
    case.refs.product_values.clear()
    reader = actor(Permission.READ, warehouse=case.command.warehouse_id)
    assert case.get(saved.header.id, reader) == saved
    with pytest.raises(ForbiddenError):
        case.get(saved.header.id, actor(Permission.READ, warehouse=uuid4()))
    with pytest.raises(NotFoundError):
        case.get(uuid4(), reader)
    with pytest.raises(ForbiddenError):
        case.list(actor(Permission.CREATE_DOCUMENT))


def test_list_filters_cannot_widen_the_users_scope(case):
    case.create(case.command, actor(Permission.CREATE_DOCUMENT))
    reader = actor(Permission.READ, warehouse=case.command.warehouse_id)
    headers, total = case.list(
        reader,
        filters=DocumentFilters(
            allowed_warehouse_ids=frozenset([case.command.warehouse_id, uuid4()])
        ),
    )
    assert len(headers) == total == 1
    assert case.repository.last_filters.allowed_warehouse_ids == frozenset(
        [case.command.warehouse_id]
    )
    headers, total = case.list(reader, filters=DocumentFilters(allowed_warehouse_ids=frozenset()))
    assert headers == [] and total == 0
    assert case.list(actor(Permission.READ))[1] == 1


def test_write_off_requires_an_existing_active_reason(case):
    if case.kind != "write_off":
        case.refs.reason_value = None
        saved = case.create(case.command, actor(Permission.CREATE_DOCUMENT))
        assert saved.header.id == case.command.id
        return
    case.refs.reason_value = None
    with pytest.raises(NotFoundError, match="reason"):
        case.create(case.command, actor(Permission.CREATE_DOCUMENT))
    case.refs.reason_value = ReasonReference(case.command.reason_id, False)
    with pytest.raises(ValidationError, match="reason"):
        case.create(case.command, actor(Permission.CREATE_DOCUMENT))
    assert case.uow.commits == 0
