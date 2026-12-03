"""remove organizations and projects modules

组织与成员（organizations / organization_members）与项目管理（projects）两个模块
从未有真实业务数据，产品上直接下线：删除引用列与三张表。

Chat 会话、知识库文档、日志的 project 维度过滤一并移除；用户归属改用
``users.organization`` 自由文本字段（该列本来就不依赖 organizations 表）。

Revision ID: f9a3b7c1d2e4
Revises: a1b2c3d4e5f6
Create Date: 2026-12-03
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f9a3b7c1d2e4"
down_revision: Union[str, None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_column("chat_sessions", "project_id")
    op.drop_column("knowledge_documents", "project_id")
    op.drop_column("logs", "project_id")
    op.drop_column("users", "organization_id")
    op.drop_table("organization_members")
    op.drop_table("organizations")
    op.drop_table("projects")


def downgrade() -> None:
    op.create_table(
        "projects",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )
    op.create_table(
        "organizations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )
    op.create_table(
        "organization_members",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "organization_id", sa.Integer(),
            sa.ForeignKey("organizations.id"), nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("role", sa.String(20), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.add_column("users", sa.Column("organization_id", sa.Integer(), nullable=True))
    op.add_column("logs", sa.Column("project_id", sa.Integer(), nullable=True))
    op.add_column("knowledge_documents", sa.Column("project_id", sa.Integer(), nullable=True))
    op.add_column("chat_sessions", sa.Column("project_id", sa.Integer(), nullable=True))
