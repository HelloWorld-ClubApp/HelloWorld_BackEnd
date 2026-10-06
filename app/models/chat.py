# 채팅 관련 모델 (Chat_001~003, 파일 연동 및 읽음 상태 포함)
# 작성자 : 엄인섭
from datetime import datetime
from typing import List, Optional
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func
from app.core.database import Base
from app.models.user import User
from app.models.file import File
from app.core.enum.chat import ChatEncryptionMode, ChatEncryptionState, ChatRoomType

class ChatRoom(Base):
    __tablename__ = "chat_rooms"
    __table_args__ = (
        CheckConstraint(
            "(encryption_mode = 'PLAINTEXT' AND encryption_state = 'DISABLED' "
            "AND current_key_version = 0) OR "
            "(encryption_mode = 'E2EE' AND "
            "((encryption_state = 'KEY_PENDING' AND current_key_version = 0) OR "
            "(encryption_state IN ('ACTIVE', 'ROTATION_REQUIRED') "
            "AND current_key_version > 0)))",
            name="ck_chat_rooms_encryption_state",
        ),
    )
    
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    owner_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    room_type: Mapped[str] = mapped_column(
        String(10),
        default=ChatRoomType.PRIVATE.value,
        server_default=ChatRoomType.PRIVATE.value,
        nullable=False,
    )
    notice: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    encryption_mode: Mapped[str] = mapped_column(
        String(10),
        default=ChatEncryptionMode.PLAINTEXT.value,
        server_default=ChatEncryptionMode.PLAINTEXT.value,
        nullable=False,
    )
    encryption_state: Mapped[str] = mapped_column(
        String(20),
        default=ChatEncryptionState.DISABLED.value,
        server_default=ChatEncryptionState.DISABLED.value,
        nullable=False,
    )
    current_key_version: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )
    
    messages: Mapped[List["Message"]] = relationship(back_populates="room", cascade="all, delete-orphan")
    participants: Mapped[List["ChatParticipant"]] = relationship(back_populates="room", cascade="all, delete-orphan")

class ChatParticipant(Base):
    __tablename__ = "chat_participants"
    
    room_id: Mapped[int] = mapped_column(ForeignKey("chat_rooms.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    is_pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    
    room: Mapped["ChatRoom"] = relationship(back_populates="participants")
    user: Mapped["User"] = relationship("User")

class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint(
            "(encryption_version = 0 AND content IS NOT NULL "
            "AND ciphertext IS NULL AND nonce IS NULL AND key_version IS NULL "
            "AND client_message_id IS NULL) "
            "OR (encryption_version = 1 AND content IS NULL "
            "AND ciphertext IS NOT NULL AND nonce IS NOT NULL "
            "AND key_version IS NOT NULL AND client_message_id IS NOT NULL)",
            name="ck_messages_encryption_payload",
        ),
        UniqueConstraint(
            "room_id",
            "client_message_id",
            name="uq_messages_room_client_message_id",
        ),
        UniqueConstraint(
            "room_id",
            "key_version",
            "nonce",
            name="uq_messages_room_key_nonce",
        ),
    )
    
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("chat_rooms.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    
    # 파일 모델 연결 (File 모델 존재 가정)
    file_id: Mapped[Optional[int]] = mapped_column(ForeignKey("files.id"), nullable=True) 
    
    content: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    encryption_version: Mapped[int] = mapped_column(
        SmallInteger,
        default=0,
        server_default="0",
        nullable=False,
    )
    ciphertext: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    nonce: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    key_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    client_message_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    
    room: Mapped["ChatRoom"] = relationship(back_populates="messages")
    user: Mapped["User"] = relationship("User")
    
    # 파일 정보를 가져오기 위한 relationship
    file: Mapped[Optional["File"]] = relationship("File", foreign_keys=[file_id])
    
    # 읽음 상태 관리 (1:N)
    read_statuses: Mapped[List["MessageReadStatus"]] = relationship(back_populates="message", cascade="all, delete-orphan")

class MessageReadStatus(Base):
    """
    메시지별 읽음 상태 관리 테이블
    특정 메시지에 대해 누가 읽었는지 기록
    """
    __tablename__ = "message_read_statuses"
    __table_args__ = (
        UniqueConstraint("message_id", "user_id", name="uq_message_read_status_message_user"),
        Index("ix_message_read_status_user_unread", "user_id", "is_read"),
    )
    
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    
    message: Mapped["Message"] = relationship(back_populates="read_statuses")
    user: Mapped["User"] = relationship("User")


class UserDeviceKey(Base):
    __tablename__ = "user_device_keys"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "device_id",
            "key_version",
            name="uq_user_device_keys_user_device_version",
        ),
        Index("ix_user_device_keys_user_active", "user_id", "is_active"),
        Index(
            "uq_user_device_keys_active_device",
            "user_id",
            "device_id",
            unique=True,
            postgresql_where=text("is_active"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    device_id: Mapped[str] = mapped_column(String(128), nullable=False)
    key_version: Mapped[int] = mapped_column(Integer, nullable=False)
    algorithm: Mapped[str] = mapped_column(String(64), nullable=False)
    public_key: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ChatRoomKeyEnvelope(Base):
    __tablename__ = "chat_room_key_envelopes"
    __table_args__ = (
        UniqueConstraint(
            "room_id",
            "key_version",
            "recipient_device_key_id",
            name="uq_chat_key_envelopes_room_version_device",
        ),
        Index("ix_chat_key_envelopes_room_version", "room_id", "key_version"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("chat_rooms.id", ondelete="CASCADE"))
    recipient_device_key_id: Mapped[int] = mapped_column(
        ForeignKey("user_device_keys.id", ondelete="RESTRICT")
    )
    created_by_user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    protocol_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    key_version: Mapped[int] = mapped_column(Integer, nullable=False)
    algorithm: Mapped[str] = mapped_column(String(64), nullable=False)
    encapsulated_key: Mapped[str] = mapped_column(Text, nullable=False)
    encrypted_room_key: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
