"""add chat management and security fields

Revision ID: chat_security_20261006
Revises: set_join_pending_20260930
Create Date: 2026-10-06 00:00:00.000000
"""
import sqlalchemy as sa
from alembic import op  # type: ignore[attr-defined]


revision = "chat_security_20261006"
down_revision = "set_join_pending_20260930"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chat_rooms", sa.Column("owner_id", sa.Integer(), nullable=True))
    op.add_column(
        "chat_rooms",
        sa.Column("room_type", sa.String(length=10), server_default="PRIVATE", nullable=False),
    )
    op.add_column("chat_rooms", sa.Column("notice", sa.Text(), nullable=True))
    op.add_column(
        "chat_rooms",
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_foreign_key(
        "fk_chat_rooms_owner_id_users",
        "chat_rooms",
        "users",
        ["owner_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "chat_participants",
        sa.Column("joined_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )

    op.execute(
        """
        UPDATE chat_rooms AS room
        SET owner_id = (
            SELECT participant.user_id
            FROM chat_participants AS participant
            WHERE participant.room_id = room.id
            ORDER BY participant.user_id
            LIMIT 1
        )
        """
    )
    op.execute(
        """
        UPDATE chat_rooms AS room
        SET room_type = CASE
            WHEN (
                SELECT COUNT(*)
                FROM chat_participants AS participant
                WHERE participant.room_id = room.id
            ) > 2 THEN 'GROUP'
            ELSE 'PRIVATE'
        END
        """
    )
    op.execute(
        """
        DELETE FROM message_read_statuses AS duplicate
        USING message_read_statuses AS original
        WHERE duplicate.message_id = original.message_id
          AND duplicate.user_id = original.user_id
          AND duplicate.id > original.id
        """
    )
    op.create_unique_constraint(
        "uq_message_read_status_message_user",
        "message_read_statuses",
        ["message_id", "user_id"],
    )
    op.create_index(
        "ix_message_read_status_user_unread",
        "message_read_statuses",
        ["user_id", "is_read"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_message_read_status_user_unread", table_name="message_read_statuses")
    op.drop_constraint(
        "uq_message_read_status_message_user",
        "message_read_statuses",
        type_="unique",
    )
    op.drop_column("chat_participants", "joined_at")
    op.drop_constraint("fk_chat_rooms_owner_id_users", "chat_rooms", type_="foreignkey")
    op.drop_column("chat_rooms", "updated_at")
    op.drop_column("chat_rooms", "notice")
    op.drop_column("chat_rooms", "room_type")
    op.drop_column("chat_rooms", "owner_id")
