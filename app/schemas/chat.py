from datetime import datetime
from typing import List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.enum.chat import ChatEncryptionMode, ChatEncryptionState, ChatRoomType
from app.schemas.chat_e2ee import AES_GCM_NONCE_BYTES, validate_base64_bytes


class ChatRoomCreate(BaseModel):
    user_ids: List[int] = Field(
        ...,
        min_length=1,
        max_length=49,
        description="User IDs to invite. The authenticated user is added automatically.",
    )
    title: str = Field(..., min_length=1, max_length=100)
    encryption_mode: ChatEncryptionMode = ChatEncryptionMode.PLAINTEXT


class ChatParticipantAddRequest(BaseModel):
    user_ids: List[int] = Field(..., min_length=1, max_length=49)


class ChatRoomUpdate(BaseModel):
    title: str = Field(..., min_length=1, max_length=100)


class ChatNoticeUpdate(BaseModel):
    notice: Optional[str] = Field(None, max_length=2000)


class MessageCreate(BaseModel):
    content: Optional[str] = Field(None, min_length=1, max_length=10000)
    file_id: Optional[int] = Field(None, description="Attached file ID")
    encryption_version: Literal[0, 1] = 0
    ciphertext: Optional[str] = Field(None, max_length=20000)
    nonce: Optional[str] = Field(None, max_length=64)
    key_version: Optional[int] = Field(None, gt=0)
    client_message_id: Optional[UUID] = None

    @field_validator("ciphertext")
    @classmethod
    def validate_ciphertext(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        return validate_base64_bytes(
            value,
            field_name="ciphertext",
            min_length=17,
            max_length=10016,
        )

    @field_validator("nonce")
    @classmethod
    def validate_nonce(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        return validate_base64_bytes(
            value,
            field_name="nonce",
            exact_length=AES_GCM_NONCE_BYTES,
        )

    @model_validator(mode="after")
    def validate_encryption_payload(self):
        encrypted_fields = (
            self.ciphertext,
            self.nonce,
            self.key_version,
            self.client_message_id,
        )
        if self.encryption_version == 0:
            if self.content is None:
                raise ValueError("content is required for plaintext messages")
            if any(value is not None for value in encrypted_fields):
                raise ValueError("encrypted fields are not allowed for plaintext messages")
        else:
            if self.content is not None:
                raise ValueError("content must be omitted for encrypted messages")
            if any(value is None for value in encrypted_fields):
                raise ValueError(
                    "ciphertext, nonce, key_version, and client_message_id are required"
                )
        return self


class ChatReadRequest(BaseModel):
    last_read_message_id: int = Field(..., gt=0)


class MessageUnreadCount(BaseModel):
    message_id: int
    unread_count: int


class ChatReadResponse(BaseModel):
    room_id: int
    user_id: int
    last_read_message_id: int
    messages: List[MessageUnreadCount]


class ChatRoomResponse(BaseModel):
    id: int
    title: str
    owner_id: Optional[int] = None
    room_type: ChatRoomType
    participant_count: int = 0
    notice: Optional[str] = None
    encryption_mode: ChatEncryptionMode = ChatEncryptionMode.PLAINTEXT
    encryption_state: ChatEncryptionState = ChatEncryptionState.DISABLED
    current_key_version: int = 0
    last_message: Optional[str] = None
    last_message_encryption_version: int = 0
    last_message_time: Optional[datetime] = None
    unread_count: int = 0
    created_at: datetime
    updated_at: datetime


class ChatParticipantResponse(BaseModel):
    user_id: int
    name: str
    is_owner: bool
    joined_at: datetime


class MessageResponse(BaseModel):
    id: int
    room_id: int
    user_id: int
    content: Optional[str] = None
    file_id: Optional[int] = None
    encryption_version: int = 0
    ciphertext: Optional[str] = None
    nonce: Optional[str] = None
    key_version: Optional[int] = None
    client_message_id: Optional[str] = None
    unread_count: int = 0
    created_at: datetime


class ChatCloudFileResponse(BaseModel):
    file_id: int
    file_url: str
    file_type: str
    file_size: int
    original_name: str
    created_at: datetime
    is_expired: bool
    is_encrypted: bool = False
    encryption_version: int = 0
    encryption_nonce: Optional[str] = None
    key_version: Optional[int] = None
    client_file_id: Optional[str] = None
