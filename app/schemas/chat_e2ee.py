import base64
import binascii
from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.enum.chat import ChatEncryptionMode, ChatEncryptionState, E2EEAlgorithm


E2EE_PROTOCOL_VERSION = 1
X25519_PUBLIC_KEY_BYTES = 32
AES_GCM_NONCE_BYTES = 12
MAX_KEY_ENVELOPE_BYTES = 512


def validate_base64_bytes(
    value: str,
    *,
    field_name: str,
    exact_length: Optional[int] = None,
    min_length: Optional[int] = None,
    max_length: Optional[int] = None,
) -> str:
    if len(value) > 30000:
        raise ValueError(f"{field_name} is too large")
    try:
        decoded = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError(f"{field_name} must be standard padded Base64") from exc
    if exact_length is not None and len(decoded) != exact_length:
        raise ValueError(f"{field_name} must decode to {exact_length} bytes")
    if min_length is not None and len(decoded) < min_length:
        raise ValueError(f"{field_name} must decode to at least {min_length} bytes")
    if max_length is not None and len(decoded) > max_length:
        raise ValueError(f"{field_name} must decode to at most {max_length} bytes")
    return value


class DeviceKeyUpsert(BaseModel):
    algorithm: E2EEAlgorithm = E2EEAlgorithm.HPKE_X25519_HKDF_SHA256_AES256GCM
    public_key: str = Field(..., max_length=128)

    @field_validator("public_key")
    @classmethod
    def validate_public_key(cls, value: str) -> str:
        return validate_base64_bytes(
            value,
            field_name="public_key",
            exact_length=X25519_PUBLIC_KEY_BYTES,
        )


class DeviceKeyResponse(BaseModel):
    id: int
    user_id: int
    device_id: str
    key_version: int
    algorithm: E2EEAlgorithm
    public_key: str
    is_active: bool
    created_at: datetime
    revoked_at: Optional[datetime] = None


class RoomDeviceKeyResponse(DeviceKeyResponse):
    user_name: str


class RoomKeyEnvelopeInput(BaseModel):
    recipient_device_key_id: int = Field(..., gt=0)
    encapsulated_key: str = Field(..., max_length=128)
    encrypted_room_key: str = Field(..., max_length=1024)

    @field_validator("encapsulated_key")
    @classmethod
    def validate_encapsulated_key(cls, value: str) -> str:
        return validate_base64_bytes(
            value,
            field_name="encapsulated_key",
            exact_length=X25519_PUBLIC_KEY_BYTES,
        )

    @field_validator("encrypted_room_key")
    @classmethod
    def validate_encrypted_room_key(cls, value: str) -> str:
        return validate_base64_bytes(
            value,
            field_name="encrypted_room_key",
            min_length=48,
            max_length=MAX_KEY_ENVELOPE_BYTES,
        )


class RoomKeyCommitRequest(BaseModel):
    protocol_version: int = Field(E2EE_PROTOCOL_VERSION, ge=1, le=1)
    algorithm: E2EEAlgorithm = E2EEAlgorithm.HPKE_X25519_HKDF_SHA256_AES256GCM
    key_version: int = Field(..., gt=0)
    envelopes: List[RoomKeyEnvelopeInput] = Field(..., min_length=1, max_length=500)

    @model_validator(mode="after")
    def validate_unique_recipients(self):
        device_key_ids = [item.recipient_device_key_id for item in self.envelopes]
        if len(device_key_ids) != len(set(device_key_ids)):
            raise ValueError("recipient_device_key_id values must be unique")
        return self


class RoomKeyEnvelopeResponse(BaseModel):
    id: int
    room_id: int
    recipient_device_key_id: int
    device_id: str
    device_key_version: int
    protocol_version: int
    key_version: int
    algorithm: E2EEAlgorithm
    encapsulated_key: str
    encrypted_room_key: str
    created_at: datetime


class E2EEStatusResponse(BaseModel):
    room_id: int
    encryption_mode: ChatEncryptionMode
    encryption_state: ChatEncryptionState
    current_key_version: int
    missing_device_key_user_ids: List[int]


class EncryptedFileResponse(BaseModel):
    file_id: int
    room_id: int
    encryption_version: int
    key_version: int
    nonce: str
    client_file_id: str
    file_size: int
    file_url: str
    download_url: str
