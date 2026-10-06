from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.enum.chat import ChatEncryptionMode, ChatEncryptionState
from app.models.chat import (
    ChatParticipant,
    ChatRoom,
    ChatRoomKeyEnvelope,
    Message,
    UserDeviceKey,
)
from app.models.user import User
from app.schemas.chat_e2ee import RoomKeyCommitRequest


class E2EEConflict(Exception):
    def __init__(self, code: str, message: str, **context: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.context = context

    def as_detail(self) -> Dict[str, Any]:
        return {"code": self.code, "message": self.message, **self.context}


def serialize_device_key(device_key: UserDeviceKey) -> Dict[str, Any]:
    return {
        "id": device_key.id,
        "user_id": device_key.user_id,
        "device_id": device_key.device_id,
        "key_version": device_key.key_version,
        "algorithm": device_key.algorithm,
        "public_key": device_key.public_key,
        "is_active": device_key.is_active,
        "created_at": device_key.created_at,
        "revoked_at": device_key.revoked_at,
    }


def mark_room_rotation_required(room: ChatRoom) -> None:
    if (
        room.encryption_mode == ChatEncryptionMode.E2EE.value
        and room.current_key_version > 0
    ):
        room.encryption_state = ChatEncryptionState.ROTATION_REQUIRED.value


def _mark_user_rooms_rotation_required(db: Session, user_id: int) -> None:
    rooms = get_user_e2ee_rooms(db, user_id)
    for room in rooms:
        room.encryption_state = ChatEncryptionState.ROTATION_REQUIRED.value


def get_user_e2ee_rooms(db: Session, user_id: int):
    return (
        db.query(ChatRoom)
        .join(ChatParticipant, ChatParticipant.room_id == ChatRoom.id)
        .filter(
            ChatParticipant.user_id == user_id,
            ChatRoom.encryption_mode == ChatEncryptionMode.E2EE.value,
            ChatRoom.current_key_version > 0,
        )
        .all()
    )


def upsert_device_key(
    db: Session,
    *,
    user_id: int,
    device_id: str,
    algorithm: str,
    public_key: str,
):
    active_key = (
        db.query(UserDeviceKey)
        .filter(
            UserDeviceKey.user_id == user_id,
            UserDeviceKey.device_id == device_id,
            UserDeviceKey.is_active == True,
        )
        .first()
    )
    if (
        active_key is not None
        and active_key.algorithm == algorithm
        and active_key.public_key == public_key
    ):
        return active_key

    try:
        if active_key is not None:
            active_key.is_active = False
            active_key.revoked_at = datetime.now(timezone.utc)

        latest_version = (
            db.query(func.max(UserDeviceKey.key_version))
            .filter(
                UserDeviceKey.user_id == user_id,
                UserDeviceKey.device_id == device_id,
            )
            .scalar()
            or 0
        )
        device_key = UserDeviceKey(
            user_id=user_id,
            device_id=device_id,
            key_version=latest_version + 1,
            algorithm=algorithm,
            public_key=public_key,
        )
        db.add(device_key)
        _mark_user_rooms_rotation_required(db, user_id)
        db.commit()
        db.refresh(device_key)
        return device_key
    except Exception:
        db.rollback()
        raise


def get_user_device_keys(db: Session, user_id: int, active_only: bool = True):
    query = db.query(UserDeviceKey).filter(UserDeviceKey.user_id == user_id)
    if active_only:
        query = query.filter(UserDeviceKey.is_active == True)
    return query.order_by(UserDeviceKey.device_id.asc(), UserDeviceKey.key_version.desc()).all()


def revoke_device_key(db: Session, user_id: int, device_id: str):
    device_key = (
        db.query(UserDeviceKey)
        .filter(
            UserDeviceKey.user_id == user_id,
            UserDeviceKey.device_id == device_id,
            UserDeviceKey.is_active == True,
        )
        .first()
    )
    if device_key is None:
        return None
    try:
        device_key.is_active = False
        device_key.revoked_at = datetime.now(timezone.utc)
        _mark_user_rooms_rotation_required(db, user_id)
        db.commit()
        db.refresh(device_key)
        return device_key
    except Exception:
        db.rollback()
        raise


def get_room_active_device_keys(db: Session, room_id: int):
    return (
        db.query(UserDeviceKey, User)
        .join(User, User.id == UserDeviceKey.user_id)
        .join(
            ChatParticipant,
            ChatParticipant.user_id == UserDeviceKey.user_id,
        )
        .filter(
            ChatParticipant.room_id == room_id,
            UserDeviceKey.is_active == True,
        )
        .order_by(UserDeviceKey.user_id.asc(), UserDeviceKey.device_id.asc())
        .all()
    )


def get_missing_device_key_user_ids(db: Session, room_id: int) -> List[int]:
    participant_user_ids = {
        row.user_id
        for row in (
            db.query(ChatParticipant.user_id)
            .filter(ChatParticipant.room_id == room_id)
            .all()
        )
    }
    keyed_user_ids = {
        device_key.user_id
        for device_key, _ in get_room_active_device_keys(db, room_id)
    }
    return sorted(participant_user_ids - keyed_user_ids)


def serialize_room_status(db: Session, room: ChatRoom) -> Dict[str, Any]:
    return {
        "room_id": room.id,
        "encryption_mode": room.encryption_mode,
        "encryption_state": room.encryption_state,
        "current_key_version": room.current_key_version,
        "missing_device_key_user_ids": get_missing_device_key_user_ids(db, room.id),
    }


def prepare_room(db: Session, room: ChatRoom):
    if room.encryption_mode == ChatEncryptionMode.E2EE.value:
        return room
    try:
        room.encryption_mode = ChatEncryptionMode.E2EE.value
        room.encryption_state = ChatEncryptionState.KEY_PENDING.value
        room.current_key_version = 0
        db.commit()
        db.refresh(room)
        return room
    except Exception:
        db.rollback()
        raise


def cancel_room_preparation(db: Session, room: ChatRoom):
    if not (
        room.encryption_mode == ChatEncryptionMode.E2EE.value
        and room.encryption_state == ChatEncryptionState.KEY_PENDING.value
        and room.current_key_version == 0
    ):
        raise E2EEConflict(
            "E2EE_ALREADY_INITIALIZED",
            "Only an uninitialized E2EE room can return to plaintext mode.",
        )
    encrypted_message_exists = (
        db.query(Message.id)
        .filter(Message.room_id == room.id, Message.encryption_version > 0)
        .first()
        is not None
    )
    if encrypted_message_exists:
        raise E2EEConflict(
            "ENCRYPTED_HISTORY_EXISTS",
            "A room with encrypted history cannot return to plaintext mode.",
        )
    try:
        room.encryption_mode = ChatEncryptionMode.PLAINTEXT.value
        room.encryption_state = ChatEncryptionState.DISABLED.value
        room.current_key_version = 0
        db.commit()
        db.refresh(room)
        return room
    except Exception:
        db.rollback()
        raise


def commit_room_key(
    db: Session,
    *,
    room: ChatRoom,
    creator_user_id: int,
    request: RoomKeyCommitRequest,
):
    if room.encryption_mode != ChatEncryptionMode.E2EE.value:
        raise E2EEConflict("E2EE_NOT_ENABLED", "Prepare E2EE before committing room keys.")

    submitted_device_key_ids = {
        item.recipient_device_key_id for item in request.envelopes
    }
    active_rows = get_room_active_device_keys(db, room.id)
    active_device_keys = {device_key.id: device_key for device_key, _ in active_rows}
    active_device_key_ids = set(active_device_keys)
    missing_user_ids = get_missing_device_key_user_ids(db, room.id)
    if missing_user_ids:
        raise E2EEConflict(
            "MISSING_DEVICE_KEYS",
            "Every participant must register at least one active device key.",
            user_ids=missing_user_ids,
        )

    if submitted_device_key_ids != active_device_key_ids:
        raise E2EEConflict(
            "DEVICE_KEY_SET_MISMATCH",
            "Envelopes must cover every active device of every current participant exactly once.",
            missing_device_key_ids=sorted(active_device_key_ids - submitted_device_key_ids),
            unexpected_device_key_ids=sorted(submitted_device_key_ids - active_device_key_ids),
        )

    mismatched_algorithms = sorted(
        device_key.id
        for device_key in active_device_keys.values()
        if device_key.algorithm != request.algorithm.value
    )
    if mismatched_algorithms:
        raise E2EEConflict(
            "DEVICE_ALGORITHM_MISMATCH",
            "Every recipient device key must use the requested room-key algorithm.",
            device_key_ids=mismatched_algorithms,
        )

    if (
        room.encryption_state == ChatEncryptionState.ACTIVE.value
        and room.current_key_version == request.key_version
    ):
        existing_envelopes = {
            row.recipient_device_key_id: (
                row.protocol_version,
                row.algorithm,
                row.encapsulated_key,
                row.encrypted_room_key,
            )
            for row in (
                db.query(ChatRoomKeyEnvelope)
                .filter(
                    ChatRoomKeyEnvelope.room_id == room.id,
                    ChatRoomKeyEnvelope.key_version == request.key_version,
                )
                .all()
            )
        }
        submitted_envelopes = {
            item.recipient_device_key_id: (
                request.protocol_version,
                request.algorithm.value,
                item.encapsulated_key,
                item.encrypted_room_key,
            )
            for item in request.envelopes
        }
        if existing_envelopes == submitted_envelopes:
            return room
        raise E2EEConflict(
            "ROOM_KEY_COMMIT_CONFLICT",
            "This key version was already committed with different envelopes.",
        )

    expected_key_version = room.current_key_version + 1
    if request.key_version != expected_key_version:
        raise E2EEConflict(
            "INVALID_KEY_VERSION",
            "The next key version must increment current_key_version by one.",
            expected_key_version=expected_key_version,
        )
    if room.encryption_state not in {
        ChatEncryptionState.KEY_PENDING.value,
        ChatEncryptionState.ROTATION_REQUIRED.value,
    }:
        raise E2EEConflict(
            "KEY_COMMIT_NOT_REQUIRED",
            "The room is not waiting for an E2EE key commit.",
        )

    try:
        db.add_all(
            [
                ChatRoomKeyEnvelope(
                    room_id=room.id,
                    recipient_device_key_id=item.recipient_device_key_id,
                    created_by_user_id=creator_user_id,
                    protocol_version=request.protocol_version,
                    key_version=request.key_version,
                    algorithm=request.algorithm.value,
                    encapsulated_key=item.encapsulated_key,
                    encrypted_room_key=item.encrypted_room_key,
                )
                for item in request.envelopes
            ]
        )
        room.current_key_version = request.key_version
        room.encryption_state = ChatEncryptionState.ACTIVE.value
        db.commit()
        db.refresh(room)
        return room
    except Exception:
        db.rollback()
        raise


def get_user_room_key_envelopes(
    db: Session,
    *,
    room_id: int,
    user_id: int,
    device_id: str,
    key_version: Optional[int] = None,
):
    query = (
        db.query(ChatRoomKeyEnvelope, UserDeviceKey)
        .join(
            UserDeviceKey,
            UserDeviceKey.id == ChatRoomKeyEnvelope.recipient_device_key_id,
        )
        .filter(
            ChatRoomKeyEnvelope.room_id == room_id,
            UserDeviceKey.user_id == user_id,
            UserDeviceKey.device_id == device_id,
        )
    )
    if key_version is not None:
        query = query.filter(ChatRoomKeyEnvelope.key_version == key_version)
    return query.order_by(ChatRoomKeyEnvelope.key_version.asc()).all()


def serialize_key_envelope(
    envelope: ChatRoomKeyEnvelope,
    device_key: UserDeviceKey,
) -> Dict[str, Any]:
    return {
        "id": envelope.id,
        "room_id": envelope.room_id,
        "recipient_device_key_id": envelope.recipient_device_key_id,
        "device_id": device_key.device_id,
        "device_key_version": device_key.key_version,
        "protocol_version": envelope.protocol_version,
        "key_version": envelope.key_version,
        "algorithm": envelope.algorithm,
        "encapsulated_key": envelope.encapsulated_key,
        "encrypted_room_key": envelope.encrypted_room_key,
        "created_at": envelope.created_at,
    }
