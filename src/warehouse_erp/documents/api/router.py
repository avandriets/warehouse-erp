"""Thin HTTP adapters: validate transport, compose commands, call use cases."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from warehouse_erp.database import get_db_session
from warehouse_erp.documents.api.schemas import (
    StockReceiptCreate,
    StockReceiptPage,
    StockReceiptResponse,
    StockReceiptUpdate,
    StockWriteOffCreate,
    StockWriteOffPage,
    StockWriteOffResponse,
    StockWriteOffUpdate,
)
from warehouse_erp.documents.application.commands import (
    ReceiptLineInput,
    SaveStockReceipt,
    SaveStockWriteOff,
    WriteOffLineInput,
)
from warehouse_erp.documents.application.service import DocumentsService
from warehouse_erp.documents.domain.base import DocumentStatus
from warehouse_erp.documents.domain.repositories import DocumentFilters
from warehouse_erp.documents.domain.stock_receipt import StockReceiptDocument
from warehouse_erp.documents.domain.stock_write_off import StockWriteOffDocument
from warehouse_erp.documents.infrastructure.unit_of_work import SqlAlchemyDocumentsUnitOfWork
from warehouse_erp.identity.api.dependencies import get_current_user
from warehouse_erp.identity.domain.entities import CurrentUser

router = APIRouter(prefix="/documents", tags=["documents"])


def get_documents_service(session: Annotated[Session, Depends(get_db_session)]) -> DocumentsService:
    return DocumentsService(SqlAlchemyDocumentsUnitOfWork(session))


def document_filters(
    warehouse_id: UUID | None = None,
    status: DocumentStatus | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    q: Annotated[str | None, Query(max_length=255)] = None,
) -> DocumentFilters:
    # Allowed warehouses are derived from the authenticated actor in Application.
    return DocumentFilters(
        warehouse_id=warehouse_id, status=status, date_from=date_from, date_to=date_to, q=q
    )


Service = Annotated[DocumentsService, Depends(get_documents_service)]
Actor = Annotated[CurrentUser, Depends(get_current_user)]
Filters = Annotated[DocumentFilters, Depends(document_filters)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


@router.post("/stock-receipts", response_model=StockReceiptResponse, status_code=201)
def create_receipt(
    payload: StockReceiptCreate, service: Service, actor: Actor
) -> StockReceiptDocument:
    command = SaveStockReceipt(
        **payload.header.model_dump(),
        lines=tuple(ReceiptLineInput(**line.model_dump()) for line in payload.lines),
    )
    return service.create_receipt(command, actor)


@router.put("/stock-receipts/{document_id}", response_model=StockReceiptResponse)
def update_receipt(
    document_id: UUID,
    payload: StockReceiptUpdate,
    service: Service,
    actor: Actor,
) -> StockReceiptDocument:
    command = SaveStockReceipt(
        id=document_id,
        **payload.header.model_dump(),
        lines=tuple(ReceiptLineInput(**line.model_dump()) for line in payload.lines),
    )
    return service.update_receipt(command, actor)


@router.get("/stock-receipts", response_model=StockReceiptPage)
def list_receipts(
    service: Service, actor: Actor, filters: Filters, limit: Limit = 50, offset: Offset = 0
) -> dict:
    items, total = service.list_receipts(actor, filters=filters, limit=limit, offset=offset)
    return {"items": items, "total": total}


@router.get("/stock-receipts/{document_id}", response_model=StockReceiptResponse)
def get_receipt(document_id: UUID, service: Service, actor: Actor) -> StockReceiptDocument:
    return service.get_receipt(document_id, actor)


@router.post("/stock-write-offs", response_model=StockWriteOffResponse, status_code=201)
def create_write_off(
    payload: StockWriteOffCreate, service: Service, actor: Actor
) -> StockWriteOffDocument:
    command = SaveStockWriteOff(
        **payload.header.model_dump(),
        lines=tuple(WriteOffLineInput(**line.model_dump()) for line in payload.lines),
    )
    return service.create_write_off(command, actor)


@router.put("/stock-write-offs/{document_id}", response_model=StockWriteOffResponse)
def update_write_off(
    document_id: UUID,
    payload: StockWriteOffUpdate,
    service: Service,
    actor: Actor,
) -> StockWriteOffDocument:
    command = SaveStockWriteOff(
        id=document_id,
        **payload.header.model_dump(),
        lines=tuple(WriteOffLineInput(**line.model_dump()) for line in payload.lines),
    )
    return service.update_write_off(command, actor)


@router.get("/stock-write-offs", response_model=StockWriteOffPage)
def list_write_offs(
    service: Service, actor: Actor, filters: Filters, limit: Limit = 50, offset: Offset = 0
) -> dict:
    items, total = service.list_write_offs(actor, filters=filters, limit=limit, offset=offset)
    return {"items": items, "total": total}


@router.get("/stock-write-offs/{document_id}", response_model=StockWriteOffResponse)
def get_write_off(document_id: UUID, service: Service, actor: Actor) -> StockWriteOffDocument:
    return service.get_write_off(document_id, actor)
