"""One request session and one atomic transaction for a whole document save."""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from warehouse_erp.catalog.infrastructure.models import ProductModel, UnitModel
from warehouse_erp.configuration.infrastructure.models import (
    AccountingSettingsModel,
    AdjustmentReasonModel,
    ConfigurationGuardModel,
)
from warehouse_erp.documents.domain.validation import (
    DocumentSavePolicy,
    ProductReference,
    ReasonReference,
    UnitReference,
    WarehouseReference,
)
from warehouse_erp.documents.infrastructure.repositories import (
    SqlAlchemyStockReceiptRepository,
    SqlAlchemyStockWriteOffRepository,
)
from warehouse_erp.inventory.domain.policies import (
    IssueStrategy,
    TrackingMode,
    WarehouseInventoryPolicy,
)
from warehouse_erp.shared.errors import ConflictError
from warehouse_erp.warehouse.infrastructure.models import WarehouseModel


class SqlAlchemyDocumentReferences:
    def __init__(self, session: Session) -> None:
        self.session = session

    def save_policy(self) -> DocumentSavePolicy:
        # Same order as settings writes, with compatible shared locks for writers
        # of different documents. Drafts do not create structural posting locks.
        guard = self.session.scalar(
            select(ConfigurationGuardModel.id)
            .where(
                ConfigurationGuardModel.id == 1,
            )
            .with_for_update(read=True)
        )
        row = self.session.execute(
            select(
                AccountingSettingsModel.accounting_timezone,
                AccountingSettingsModel.changes_locked_through,
            ).with_for_update(read=True)
        ).one_or_none()
        if guard is None or row is None:
            raise RuntimeError("Accounting settings must be migrated before saving documents")
        return DocumentSavePolicy(row.accounting_timezone, row.changes_locked_through)

    def warehouse(self, warehouse_id: UUID) -> WarehouseReference | None:
        row = self.session.execute(
            select(
                WarehouseModel.id,
                WarehouseModel.active,
                WarehouseModel.address_storage_enabled,
                WarehouseModel.tracking_mode,
                WarehouseModel.issue_strategy,
            )
            .where(WarehouseModel.id == str(warehouse_id))
            .with_for_update(read=True)
        ).one_or_none()
        if row is None:
            return None
        return WarehouseReference(
            UUID(row.id),
            row.active,
            row.address_storage_enabled,
            WarehouseInventoryPolicy(
                TrackingMode(row.tracking_mode), IssueStrategy(row.issue_strategy)
            ),
        )

    def products(self, product_ids: set[UUID]) -> dict[UUID, ProductReference]:
        if not product_ids:
            return {}
        rows = self.session.execute(
            select(
                ProductModel.id,
                ProductModel.active,
                ProductModel.storage_unit_id,
                ProductModel.batch_expiry_required,
            )
            .where(ProductModel.id.in_(list(map(str, product_ids))))
            .order_by(ProductModel.id)
            .with_for_update(read=True)
        )
        return {
            UUID(row.id): ProductReference(
                UUID(row.id), row.active, UUID(row.storage_unit_id), row.batch_expiry_required
            )
            for row in rows
        }

    def units(self, unit_ids: set[UUID]) -> dict[UUID, UnitReference]:
        if not unit_ids:
            return {}
        rows = self.session.execute(
            select(UnitModel.id, UnitModel.active)
            .where(UnitModel.id.in_(list(map(str, unit_ids))))
            .order_by(UnitModel.id)
            .with_for_update(read=True)
        )
        return {UUID(row.id): UnitReference(UUID(row.id), row.active) for row in rows}

    def reason(self, reason_id: UUID) -> ReasonReference | None:
        row = self.session.execute(
            select(AdjustmentReasonModel.id, AdjustmentReasonModel.active)
            .where(AdjustmentReasonModel.id == str(reason_id))
            .with_for_update(read=True)
        ).one_or_none()
        return None if row is None else ReasonReference(UUID(row.id), row.active)


class SqlAlchemyDocumentsUnitOfWork:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.receipts = SqlAlchemyStockReceiptRepository(session)
        self.write_offs = SqlAlchemyStockWriteOffRepository(session)
        self.references = SqlAlchemyDocumentReferences(session)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Own the request transaction, including any preceding authentication reads.

        Do not nest this use case inside another write use case. The service reads
        back assigned numbers before commit and returns only after commit succeeds.
        """
        try:
            yield
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise ConflictError("Document identifiers or references conflict") from exc
        except OperationalError as exc:
            self.session.rollback()
            if exc.orig.args[0] in {1205, 1213}:
                raise ConflictError("Concurrent document save; retry the transaction") from exc
            raise
        except Exception:
            self.session.rollback()
            raise
