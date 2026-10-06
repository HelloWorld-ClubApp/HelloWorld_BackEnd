# 파일 상세 메타데이터 관리 모델
# 작성자 : 엄인섭
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func
from app.core.database import Base

class File(Base):
    """
    [파일 테이블]
    JPG, PNG, PDF 등 모든 미디어 파일의 상세 메타데이터 관리
    """
    __tablename__ = "files"
    __table_args__ = (
        CheckConstraint(
            "(is_encrypted = false AND encryption_version = 0 "
            "AND encryption_nonce IS NULL AND key_version IS NULL "
            "AND chat_room_id IS NULL AND client_file_id IS NULL) "
            "OR (is_encrypted = true AND encryption_version = 1 "
            "AND encryption_nonce IS NOT NULL AND key_version IS NOT NULL "
            "AND chat_room_id IS NOT NULL AND client_file_id IS NOT NULL)",
            name="ck_files_encryption_metadata",
        ),
        UniqueConstraint(
            "chat_room_id",
            "client_file_id",
            name="uq_files_room_client_file_id",
        ),
        UniqueConstraint(
            "chat_room_id",
            "key_version",
            "encryption_nonce",
            name="uq_files_room_key_nonce",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    file_url: Mapped[str] = mapped_column(String(500), nullable=False) # 파일의 URL
    file_type: Mapped[str] = mapped_column(String(50), nullable=False) # 파일의 형식 (JPG, PNG 등)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False) # 파일의 크기 (Byte)
    original_name: Mapped[str] = mapped_column(String(255), nullable=False) # 파일의 이름
    is_encrypted: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
    )
    encryption_version: Mapped[int] = mapped_column(
        SmallInteger,
        default=0,
        server_default="0",
        nullable=False,
    )
    encryption_nonce: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    key_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    chat_room_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey(
            "chat_rooms.id",
            name="fk_files_chat_room_id_chat_rooms",
            ondelete="CASCADE",
            use_alter=True,
        ),
        nullable=True,
    )
    uploaded_by_user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey(
            "users.id",
            name="fk_files_uploaded_by_user_id_users",
            ondelete="SET NULL",
            use_alter=True,
        ),
        nullable=True,
    )
    client_file_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
