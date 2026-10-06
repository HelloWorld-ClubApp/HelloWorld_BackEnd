"""add chat E2EE storage and key lifecycle scaffolding

Revision ID: chat_e2ee_20261006
Revises: chat_security_20261006
Create Date: 2026-10-06 12:00:00.000000
"""
import sqlalchemy as sa
from alembic import op  # type: ignore[attr-defined]


revision = "chat_e2ee_20261006"
down_revision = "chat_security_20261006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chat_rooms",
        sa.Column(
            "encryption_mode",
            sa.String(length=10),
            server_default=sa.text("'PLAINTEXT'"),
            nullable=False,
        ),
    )
    op.add_column(
        "chat_rooms",
        sa.Column(
            "encryption_state",
            sa.String(length=20),
            server_default=sa.text("'DISABLED'"),
            nullable=False,
        ),
    )
    op.add_column(
        "chat_rooms",
        sa.Column(
            "current_key_version",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_chat_rooms_encryption_state",
        "chat_rooms",
        "(encryption_mode = 'PLAINTEXT' AND encryption_state = 'DISABLED' "
        "AND current_key_version = 0) OR "
        "(encryption_mode = 'E2EE' AND "
        "((encryption_state = 'KEY_PENDING' AND current_key_version = 0) OR "
        "(encryption_state IN ('ACTIVE', 'ROTATION_REQUIRED') "
        "AND current_key_version > 0)))",
    )

    op.add_column(
        "messages",
        sa.Column(
            "encryption_version",
            sa.SmallInteger(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column("messages", sa.Column("ciphertext", sa.Text(), nullable=True))
    op.add_column("messages", sa.Column("nonce", sa.String(length=64), nullable=True))
    op.add_column("messages", sa.Column("key_version", sa.Integer(), nullable=True))
    op.add_column(
        "messages",
        sa.Column("client_message_id", sa.String(length=36), nullable=True),
    )
    op.alter_column(
        "messages",
        "content",
        existing_type=sa.Text(),
        nullable=True,
    )
    op.create_unique_constraint(
        "uq_messages_room_client_message_id",
        "messages",
        ["room_id", "client_message_id"],
    )
    op.create_check_constraint(
        "ck_messages_encryption_payload",
        "messages",
        "(encryption_version = 0 AND content IS NOT NULL "
        "AND ciphertext IS NULL AND nonce IS NULL AND key_version IS NULL "
        "AND client_message_id IS NULL) "
        "OR (encryption_version = 1 AND content IS NULL "
        "AND ciphertext IS NOT NULL AND nonce IS NOT NULL "
        "AND key_version IS NOT NULL AND client_message_id IS NOT NULL)",
    )

    op.add_column(
        "files",
        sa.Column(
            "is_encrypted",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column(
        "files",
        sa.Column(
            "encryption_version",
            sa.SmallInteger(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "files",
        sa.Column("encryption_nonce", sa.String(length=64), nullable=True),
    )
    op.add_column("files", sa.Column("key_version", sa.Integer(), nullable=True))
    op.add_column("files", sa.Column("chat_room_id", sa.Integer(), nullable=True))
    op.add_column("files", sa.Column("uploaded_by_user_id", sa.Integer(), nullable=True))
    op.add_column(
        "files",
        sa.Column("client_file_id", sa.String(length=36), nullable=True),
    )
    op.create_foreign_key(
        "fk_files_chat_room_id_chat_rooms",
        "files",
        "chat_rooms",
        ["chat_room_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_files_uploaded_by_user_id_users",
        "files",
        "users",
        ["uploaded_by_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_unique_constraint(
        "uq_files_room_client_file_id",
        "files",
        ["chat_room_id", "client_file_id"],
    )
    op.create_check_constraint(
        "ck_files_encryption_metadata",
        "files",
        "(is_encrypted = false AND encryption_version = 0 "
        "AND encryption_nonce IS NULL AND key_version IS NULL "
        "AND chat_room_id IS NULL AND client_file_id IS NULL) "
        "OR (is_encrypted = true AND encryption_version = 1 "
        "AND encryption_nonce IS NOT NULL AND key_version IS NOT NULL "
        "AND chat_room_id IS NOT NULL AND client_file_id IS NOT NULL)",
    )

    op.create_table(
        "user_device_keys",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("device_id", sa.String(length=128), nullable=False),
        sa.Column("key_version", sa.Integer(), nullable=False),
        sa.Column("algorithm", sa.String(length=64), nullable=False),
        sa.Column("public_key", sa.Text(), nullable=False),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id",
            "device_id",
            "key_version",
            name="uq_user_device_keys_user_device_version",
        ),
    )
    op.create_index(
        "ix_user_device_keys_id",
        "user_device_keys",
        ["id"],
        unique=False,
    )
    op.create_index(
        "ix_user_device_keys_user_active",
        "user_device_keys",
        ["user_id", "is_active"],
        unique=False,
    )
    op.create_table(
        "chat_room_key_envelopes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("room_id", sa.Integer(), nullable=False),
        sa.Column("recipient_device_key_id", sa.Integer(), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("protocol_version", sa.SmallInteger(), nullable=False),
        sa.Column("key_version", sa.Integer(), nullable=False),
        sa.Column("algorithm", sa.String(length=64), nullable=False),
        sa.Column("encapsulated_key", sa.Text(), nullable=False),
        sa.Column("encrypted_room_key", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["room_id"], ["chat_rooms.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["recipient_device_key_id"],
            ["user_device_keys.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "room_id",
            "key_version",
            "recipient_device_key_id",
            name="uq_chat_key_envelopes_room_version_device",
        ),
    )
    op.create_index(
        "ix_chat_room_key_envelopes_id",
        "chat_room_key_envelopes",
        ["id"],
        unique=False,
    )
    op.create_index(
        "ix_chat_key_envelopes_room_version",
        "chat_room_key_envelopes",
        ["room_id", "key_version"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_chat_key_envelopes_room_version",
        table_name="chat_room_key_envelopes",
    )
    op.drop_index("ix_chat_room_key_envelopes_id", table_name="chat_room_key_envelopes")
    op.drop_table("chat_room_key_envelopes")

    op.drop_index("ix_user_device_keys_user_active", table_name="user_device_keys")
    op.drop_index("ix_user_device_keys_id", table_name="user_device_keys")
    op.drop_table("user_device_keys")

    op.drop_constraint("ck_files_encryption_metadata", "files", type_="check")
    op.drop_constraint("uq_files_room_client_file_id", "files", type_="unique")
    op.drop_constraint("fk_files_uploaded_by_user_id_users", "files", type_="foreignkey")
    op.drop_constraint("fk_files_chat_room_id_chat_rooms", "files", type_="foreignkey")
    op.drop_column("files", "client_file_id")
    op.drop_column("files", "uploaded_by_user_id")
    op.drop_column("files", "chat_room_id")
    op.drop_column("files", "key_version")
    op.drop_column("files", "encryption_nonce")
    op.drop_column("files", "encryption_version")
    op.drop_column("files", "is_encrypted")

    op.drop_constraint("ck_messages_encryption_payload", "messages", type_="check")
    op.drop_constraint("uq_messages_room_client_message_id", "messages", type_="unique")
    op.alter_column(
        "messages",
        "content",
        existing_type=sa.Text(),
        nullable=False,
    )
    op.drop_column("messages", "client_message_id")
    op.drop_column("messages", "key_version")
    op.drop_column("messages", "nonce")
    op.drop_column("messages", "ciphertext")
    op.drop_column("messages", "encryption_version")

    op.drop_constraint("ck_chat_rooms_encryption_state", "chat_rooms", type_="check")
    op.drop_column("chat_rooms", "current_key_version")
    op.drop_column("chat_rooms", "encryption_state")
    op.drop_column("chat_rooms", "encryption_mode")
