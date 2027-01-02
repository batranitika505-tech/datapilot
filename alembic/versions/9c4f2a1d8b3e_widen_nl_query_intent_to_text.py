"""widen natural_language_queries intent to text

Revision ID: 9c4f2a1d8b3e
Revises: e07be28e2bad
Create Date: 2026-12-31 23:05:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "9c4f2a1d8b3e"
down_revision: Union[str, Sequence[str], None] = "e07be28e2bad"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Widen natural_language_queries.intent from VARCHAR(64) to TEXT."""
    op.alter_column(
        "natural_language_queries",
        "intent",
        existing_type=sa.String(length=64),
        type_=sa.Text(),
        existing_nullable=True,
    )


def downgrade() -> None:
    """Revert natural_language_queries.intent to VARCHAR(64)."""
    op.alter_column(
        "natural_language_queries",
        "intent",
        existing_type=sa.Text(),
        type_=sa.String(length=64),
        existing_nullable=True,
        postgresql_using="LEFT(intent, 64)",
    )
