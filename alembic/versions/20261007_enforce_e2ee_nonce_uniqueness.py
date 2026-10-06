"""enforce E2EE nonce uniqueness

Revision ID: e2ee_nonce_unique_20261007
Revises: active_device_key_20261007
Create Date: 2026-10-07 00:30:00.000000
"""
from alembic import op  # type: ignore[attr-defined]


revision = "e2ee_nonce_unique_20261007"
down_revision = "active_device_key_20261007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_messages_room_key_nonce",
        "messages",
        ["room_id", "key_version", "nonce"],
    )
    op.create_unique_constraint(
        "uq_files_room_key_nonce",
        "files",
        ["chat_room_id", "key_version", "encryption_nonce"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_files_room_key_nonce", "files", type_="unique")
    op.drop_constraint("uq_messages_room_key_nonce", "messages", type_="unique")
