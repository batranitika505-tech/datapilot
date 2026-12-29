import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class DiscoveredSchema(Base):
    __tablename__ = "discovered_schemas"
    __table_args__ = (
        UniqueConstraint("connection_id", "schema_name", name="uq_discovered_schemas_conn_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    connection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("database_connections.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    schema_name: Mapped[str] = mapped_column(String(255), nullable=False)
    owner: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_accessible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    connection = relationship("DatabaseConnection", back_populates="schemas")
    tables = relationship(
        "DiscoveredTable",
        back_populates="schema",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class DiscoveredTable(Base):
    __tablename__ = "discovered_tables"
    __table_args__ = (
        UniqueConstraint("schema_id", "table_name", name="uq_discovered_tables_schema_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    connection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("database_connections.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    schema_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("discovered_schemas.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    schema_name: Mapped[str] = mapped_column(String(255), nullable=False)
    table_name: Mapped[str] = mapped_column(String(255), nullable=False)
    table_type: Mapped[str] = mapped_column(String(32), nullable=False, default="table")
    owner: Mapped[str | None] = mapped_column(String(255), nullable=True)
    estimated_rows: Mapped[int | None] = mapped_column(Integer, nullable=True)
    primary_key_columns: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    schema = relationship("DiscoveredSchema", back_populates="tables")
    columns = relationship(
        "DiscoveredColumn",
        back_populates="table",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="DiscoveredColumn.ordinal_position",
    )
    indexes = relationship(
        "DiscoveredIndex",
        back_populates="table",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    outgoing_relationships = relationship(
        "DiscoveredRelationship",
        back_populates="source_table_rel",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class DiscoveredColumn(Base):
    __tablename__ = "discovered_columns"
    __table_args__ = (
        UniqueConstraint("table_id", "column_name", name="uq_discovered_columns_table_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    table_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("discovered_tables.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    column_name: Mapped[str] = mapped_column(String(255), nullable=False)
    ordinal_position: Mapped[int] = mapped_column(Integer, nullable=False)
    data_type: Mapped[str] = mapped_column(String(255), nullable=False)
    udt_name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_nullable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    default_expression: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_primary_key: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_foreign_key: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    table = relationship("DiscoveredTable", back_populates="columns")


class DiscoveredRelationship(Base):
    __tablename__ = "discovered_relationships"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    connection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("database_connections.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_table_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("discovered_tables.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    constraint_name: Mapped[str] = mapped_column(String(255), nullable=False)
    source_schema: Mapped[str] = mapped_column(String(255), nullable=False)
    source_table: Mapped[str] = mapped_column(String(255), nullable=False)
    source_columns: Mapped[list] = mapped_column(JSON, nullable=False)
    target_schema: Mapped[str] = mapped_column(String(255), nullable=False)
    target_table: Mapped[str] = mapped_column(String(255), nullable=False)
    target_columns: Mapped[list] = mapped_column(JSON, nullable=False)
    on_update: Mapped[str] = mapped_column(String(32), nullable=False, default="NO ACTION")
    on_delete: Mapped[str] = mapped_column(String(32), nullable=False, default="NO ACTION")
    relationship_type: Mapped[str] = mapped_column(String(32), nullable=False, default="foreign_key")

    source_table_rel = relationship("DiscoveredTable", back_populates="outgoing_relationships")


class DiscoveredIndex(Base):
    __tablename__ = "discovered_indexes"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    table_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("discovered_tables.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    index_name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_unique: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    index_method: Mapped[str | None] = mapped_column(String(64), nullable=True)
    columns_or_expressions: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    table = relationship("DiscoveredTable", back_populates="indexes")
