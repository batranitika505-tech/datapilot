import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class NaturalLanguageQuery(Base):
    __tablename__ = "natural_language_queries"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    connection_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("database_connections.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    investigation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("investigations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    question: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    normalized_question: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        index=True,
    )

    intent: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    interpretation_json: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    context_summary_json: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    generated_sql: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    initial_generated_sql: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    schema_fingerprint: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    sql_parameters_json: Mapped[list | None] = mapped_column(
        JSON,
        nullable=True,
    )

    sql_explanation: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    answer_summary: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    confidence: Mapped[str | None] = mapped_column(
        String(16),
        nullable=True,
    )

    clarification_questions: Mapped[list] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )

    retry_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )

    query_execution_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("query_executions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    llm_provider: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )

    llm_model: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )

    token_usage_json: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
    )

    error_category: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
