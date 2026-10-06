"""enforce one active key per user device

Revision ID: active_device_key_20261007
Revises: chat_e2ee_20261006
Create Date: 2026-10-07 00:00:00.000000
"""
import sqlalchemy as sa
from alembic import op  # type: ignore[attr-defined]


revision = "active_device_key_20261007"
down_revision = "chat_e2ee_20261006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_user_device_keys_active_device",
        "user_device_keys",
        ["user_id", "device_id"],
        unique=True,
        postgresql_where=sa.text("is_active"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_user_device_keys_active_device",
        table_name="user_device_keys",
    )
