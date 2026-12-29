import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String, Text, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class DatasetImport(Base):
    __tablename__ = "dataset_imports"
    __table_args__ = (
        Index(
            "uq_dataset_imports_dataset_version",
            "dataset_id",
            "import_version",
            unique=True,
            postgresql_where=text("status = 'succeeded' AND import_version IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("datasets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    original_filename: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    destination_database: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    destination_schema: Mapped[str] = mapped_column(
        String(63),
        nullable=False,
        default="datapilot_data",
    )

    destination_table: Mapped[str] = mapped_column(
        String(63),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
    )

    import_version: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    import_config: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
    )

    column_mapping: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
    )

    inferred_types: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
    )

    confirmed_types: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
    )

    source_row_count: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    imported_row_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )

    imported_column_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )

    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    duration_ms: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    failure_category: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    failure_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    dataset = relationship("Dataset", back_populates="imports")
