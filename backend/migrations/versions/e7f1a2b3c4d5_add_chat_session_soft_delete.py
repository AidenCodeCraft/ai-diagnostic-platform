"""add chat session soft delete markers

Revision ID: e7f1a2b3c4d5
Revises: d4e5f6a7b8c9, b2c3d4e5f6a7
Create Date: 2026-12-01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e7f1a2b3c4d5"
down_revision: Union[str, Sequence[str], None] = ("d4e5f6a7b8c9", "b2c3d4e5f6a7")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "chat_sessions",
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("chat_sessions", sa.Column("deleted_at", sa.DateTime(), nullable=True))
    op.create_index("ix_chat_sessions_is_deleted", "chat_sessions", ["is_deleted"])


def downgrade() -> None:
    op.drop_index("ix_chat_sessions_is_deleted", table_name="chat_sessions")
    op.drop_column("chat_sessions", "deleted_at")
    op.drop_column("chat_sessions", "is_deleted")
