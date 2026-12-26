"""Four document tables; domain classes remain independent of SQLAlchemy."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Sequence,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from warehouse_erp.database import Base

STOCK_RECEIPT_SEQUENCE = Sequence(
    "stock_receipt_number_seq",
    start=1,
    maxvalue=10**18 - 1,
    cycle=False,
    metadata=Base.metadata,
)
STOCK_WRITE_OFF_SEQUENCE = Sequence(
    "stock_write_off_number_seq",
    start=1,
    maxvalue=10**18 - 1,
    cycle=False,
    metadata=Base.metadata,
)


class DocumentHeaderColumns:
    """SQLAlchemy mixin: columns are copied into each concrete table."""

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    document_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    number: Mapped[str] = mapped_column(String(64), nullable=False)
    author_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=False
    )
    warehouse_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    comment: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="DRAFT", server_default="DRAFT"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DocumentLineColumns:
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    product_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("catalog_products.id", ondelete="RESTRICT"), nullable=False
    )
    quantity: Mapped[Decimal] = mapped_column(Numeric(24, 9), nullable=False)
    unit_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("catalog_units.id", ondelete="RESTRICT"), nullable=False
    )
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class StockReceiptModel(DocumentHeaderColumns, Base):
    __tablename__ = "stock_receipts"

    auto_number: Mapped[int] = mapped_column(
        BigInteger,
        STOCK_RECEIPT_SEQUENCE,
        nullable=False,
    )

    lines: Mapped[list["StockReceiptLineModel"]] = relationship(
        back_populates="document",
        order_by="StockReceiptLineModel.line_number",
        lazy="raise",
        passive_deletes="all",
    )

    __table_args__ = (
        CheckConstraint("status IN ('DRAFT', 'POSTED')", name="ck_stock_receipts_status"),
        Index("ix_stock_receipts_warehouse_date", "warehouse_id", "document_date", "id"),
        UniqueConstraint("number", name="uq_stock_receipts_number"),
        UniqueConstraint("auto_number", name="uq_stock_receipts_auto_number"),
    )


class StockReceiptLineModel(DocumentLineColumns, Base):
    __tablename__ = "stock_receipt_lines"

    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("stock_receipts.id", ondelete="RESTRICT"), nullable=False
    )
    price: Mapped[Decimal] = mapped_column(Numeric(24, 9), nullable=False)
    amount: Mapped[Decimal] = mapped_column(
        Numeric(48, 18), Computed("quantity * price", persisted=True)
    )
    document: Mapped[StockReceiptModel] = relationship(back_populates="lines", lazy="raise")

    __table_args__ = (
        UniqueConstraint("document_id", "line_number", name="uq_stock_receipt_line_number"),
        UniqueConstraint("document_id", "product_id", name="uq_stock_receipt_line_product"),
        CheckConstraint("quantity > 0", name="ck_stock_receipt_line_quantity"),
        CheckConstraint("price >= 0", name="ck_stock_receipt_line_price"),
        CheckConstraint("line_number > 0", name="ck_stock_receipt_line_number"),
    )


class StockWriteOffModel(DocumentHeaderColumns, Base):
    __tablename__ = "stock_write_offs"

    auto_number: Mapped[int] = mapped_column(
        BigInteger,
        STOCK_WRITE_OFF_SEQUENCE,
        nullable=False,
    )

    reason_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("configuration_adjustment_reasons.id", ondelete="RESTRICT"),
        nullable=False,
    )
    lines: Mapped[list["StockWriteOffLineModel"]] = relationship(
        back_populates="document",
        order_by="StockWriteOffLineModel.line_number",
        lazy="raise",
        passive_deletes="all",
    )

    __table_args__ = (
        CheckConstraint("status IN ('DRAFT', 'POSTED')", name="ck_stock_write_offs_status"),
        Index("ix_stock_write_offs_warehouse_date", "warehouse_id", "document_date", "id"),
        UniqueConstraint("number", name="uq_stock_write_offs_number"),
        UniqueConstraint("auto_number", name="uq_stock_write_offs_auto_number"),
    )


class StockWriteOffLineModel(DocumentLineColumns, Base):
    __tablename__ = "stock_write_off_lines"

    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("stock_write_offs.id", ondelete="RESTRICT"), nullable=False
    )
    document: Mapped[StockWriteOffModel] = relationship(back_populates="lines", lazy="raise")

    __table_args__ = (
        UniqueConstraint("document_id", "line_number", name="uq_stock_write_off_line_number"),
        UniqueConstraint("document_id", "product_id", name="uq_stock_write_off_line_product"),
        CheckConstraint("quantity > 0", name="ck_stock_write_off_line_quantity"),
        CheckConstraint("line_number > 0", name="ck_stock_write_off_line_number"),
    )


class IssuedDocumentNumberModel(Base):
    """Reservations outlive document deletion and changes to formatting rules."""

    __tablename__ = "issued_document_numbers"

    document_type: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("configuration_numbering.document_type", ondelete="RESTRICT"),
        primary_key=True,
    )
    number: Mapped[str] = mapped_column(String(64), primary_key=True)
    auto_number: Mapped[int] = mapped_column(BigInteger, nullable=False)
    document_id: Mapped[str] = mapped_column(String(36), nullable=False)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("document_type", "document_id", name="uq_issued_number_document"),
        UniqueConstraint("document_type", "auto_number", name="uq_issued_auto_number"),
    )
