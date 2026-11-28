"""add upload request_id for idempotent log upload / message recovery

Revision ID: d4e5f6a7b8c9
Revises: b8d0e2f4a6c1
Create Date: 2026-11-28
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, None] = "b8d0e2f4a6c1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("chat_messages", sa.Column("request_id", sa.String(length=64), nullable=True))
    op.create_index("ix_chat_messages_request_id", "chat_messages", ["request_id"])
    op.add_column("logs", sa.Column("request_id", sa.String(length=64), nullable=True))
    op.create_index("ix_logs_request_id", "logs", ["request_id"])


def downgrade() -> None:
    op.drop_index("ix_logs_request_id", table_name="logs")
    op.drop_column("logs", "request_id")
    op.drop_index("ix_chat_messages_request_id", table_name="chat_messages")
    op.drop_column("chat_messages", "request_id")
