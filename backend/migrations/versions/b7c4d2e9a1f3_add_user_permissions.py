"""add users.permissions json column

为「用户管理 → 权限」加一列：单用户在角色默认权限之外的额外配置。
只存与角色默认不同的格子（``True`` 加授 / ``False`` 收回），空值表示完全跟随角色默认。

Revision ID: b7c4d2e9a1f3
Revises: f9a3b7c1d2e4
Create Date: 2026-12-03
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b7c4d2e9a1f3"
down_revision: Union[str, None] = "f9a3b7c1d2e4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "users" not in inspector.get_table_names():
        return
    columns = {c["name"] for c in inspector.get_columns("users")}
    if "permissions" in columns:
        return
    op.add_column("users", sa.Column("permissions", sa.JSON(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "users" not in inspector.get_table_names():
        return
    columns = {c["name"] for c in inspector.get_columns("users")}
    if "permissions" not in columns:
        return
    op.drop_column("users", "permissions")
