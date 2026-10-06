from typing import Any, Dict, List, Optional

from sqlalchemy import and_, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.enum.chat import ChatEncryptionMode, ChatEncryptionState, ChatRoomType
from app.core.enum.user import JoinStatus
from app.crud.crud_chat_e2ee import mark_room_rotation_required
from app.models.chat import ChatParticipant, ChatRoom, Message, MessageReadStatus
from app.models.user import User


MAX_CHAT_PARTICIPANTS = 50


class MessageConflict(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def get_chat_room(db: Session, room_id: int):
    return db.query(ChatRoom).filter(ChatRoom.id == room_id).first()


def get_existing_private_room(
    db: Session,
    user_ids: List[int],
    encryption_mode: ChatEncryptionMode = ChatEncryptionMode.PLAINTEXT,
):
    unique_user_ids = sorted(set(user_ids))
    if len(unique_user_ids) != 2:
        return None

    candidate_room_ids = [
        row.room_id
        for row in (
            db.query(ChatParticipant.room_id)
            .filter(ChatParticipant.user_id.in_(unique_user_ids))
            .group_by(ChatParticipant.room_id)
            .having(func.count(ChatParticipant.user_id) == 2)
            .all()
        )
    ]
    if not candidate_room_ids:
        return None

    for room in (
        db.query(ChatRoom)
        .filter(
            ChatRoom.id.in_(candidate_room_ids),
            ChatRoom.room_type == ChatRoomType.PRIVATE.value,
            ChatRoom.encryption_mode == encryption_mode.value,
        )
        .all()
    ):
        participant_count = (
            db.query(ChatParticipant)
            .filter(ChatParticipant.room_id == room.id)
            .count()
        )
        if participant_count == 2:
            return room
    return None


def get_eligible_user_ids(db: Session, user_ids: List[int]) -> set[int]:
    if not user_ids:
        return set()
    return {
        row.id
        for row in (
            db.query(User.id)
            .filter(
                User.id.in_(set(user_ids)),
                User.is_deleted == False,
                User.join_status == JoinStatus.APPROVED.value,
            )
            .all()
        )
    }


def create_chat_room(
    db: Session,
    title: str,
    user_ids: List[int],
    owner_id: int,
    encryption_mode: ChatEncryptionMode = ChatEncryptionMode.PLAINTEXT,
):
    unique_user_ids = sorted(set(user_ids))
    room_type = (
        ChatRoomType.PRIVATE.value
        if len(unique_user_ids) == 2
        else ChatRoomType.GROUP.value
    )
    encryption_state = (
        ChatEncryptionState.KEY_PENDING.value
        if encryption_mode == ChatEncryptionMode.E2EE
        else ChatEncryptionState.DISABLED.value
    )
    room = ChatRoom(
        title=title.strip(),
        owner_id=owner_id,
        room_type=room_type,
        encryption_mode=encryption_mode.value,
        encryption_state=encryption_state,
        current_key_version=0,
    )
    try:
        db.add(room)
        db.flush()
        db.add_all(
            [
                ChatParticipant(room_id=room.id, user_id=user_id)
                for user_id in unique_user_ids
            ]
        )
        db.commit()
        db.refresh(room)
        return room
    except Exception:
        db.rollback()
        raise


def get_unread_count_map(db: Session, message_ids: List[int]) -> Dict[int, int]:
    if not message_ids:
        return {}
    rows = (
        db.query(MessageReadStatus.message_id, func.count(MessageReadStatus.user_id))
        .join(Message, Message.id == MessageReadStatus.message_id)
        .join(
            ChatParticipant,
            and_(
                ChatParticipant.room_id == Message.room_id,
                ChatParticipant.user_id == MessageReadStatus.user_id,
            ),
        )
        .filter(
            MessageReadStatus.message_id.in_(message_ids),
            MessageReadStatus.is_read == False,
        )
        .group_by(MessageReadStatus.message_id)
        .all()
    )
    return {message_id: count for message_id, count in rows}


def serialize_message(db: Session, message: Message) -> Dict[str, Any]:
    unread_count = get_unread_count_map(db, [message.id]).get(message.id, 0)
    return {
        "id": message.id,
        "room_id": message.room_id,
        "user_id": message.user_id,
        "content": message.content,
        "file_id": message.file_id,
        "encryption_version": message.encryption_version,
        "ciphertext": message.ciphertext,
        "nonce": message.nonce,
        "key_version": message.key_version,
        "client_message_id": message.client_message_id,
        "created_at": message.created_at,
        "unread_count": unread_count,
    }


def serialize_room(db: Session, room: ChatRoom, user_id: int) -> Dict[str, Any]:
    last_message = (
        db.query(Message)
        .filter(Message.room_id == room.id)
        .order_by(Message.id.desc())
        .first()
    )
    unread_count = (
        db.query(MessageReadStatus)
        .join(Message, Message.id == MessageReadStatus.message_id)
        .filter(
            Message.room_id == room.id,
            MessageReadStatus.user_id == user_id,
            MessageReadStatus.is_read == False,
        )
        .count()
    )
    participant_count = (
        db.query(ChatParticipant)
        .filter(ChatParticipant.room_id == room.id)
        .count()
    )
    return {
        "id": room.id,
        "title": room.title,
        "owner_id": room.owner_id,
        "room_type": room.room_type,
        "participant_count": participant_count,
        "notice": room.notice,
        "encryption_mode": room.encryption_mode,
        "encryption_state": room.encryption_state,
        "current_key_version": room.current_key_version,
        "last_message": last_message.content if last_message else None,
        "last_message_encryption_version": (
            last_message.encryption_version if last_message else 0
        ),
        "last_message_time": last_message.created_at if last_message else room.created_at,
        "unread_count": unread_count,
        "created_at": room.created_at,
        "updated_at": room.updated_at,
    }


def get_user_rooms(
    db: Session,
    user_id: int,
    room_type: Optional[ChatRoomType] = None,
):
    query = (
        db.query(ChatRoom, ChatParticipant.is_pinned)
        .join(ChatParticipant, ChatParticipant.room_id == ChatRoom.id)
        .filter(ChatParticipant.user_id == user_id)
    )
    if room_type is not None:
        query = query.filter(ChatRoom.room_type == room_type.value)

    rows = query.order_by(
        ChatParticipant.is_pinned.desc(),
        ChatRoom.updated_at.desc(),
    ).all()
    return [serialize_room(db, room, user_id) for room, _ in rows]


def get_room_participants(db: Session, room_id: int):
    room = get_chat_room(db, room_id)
    if room is None:
        return []
    rows = (
        db.query(ChatParticipant, User)
        .join(User, User.id == ChatParticipant.user_id)
        .filter(ChatParticipant.room_id == room_id)
        .order_by(ChatParticipant.joined_at.asc(), ChatParticipant.user_id.asc())
        .all()
    )
    return [
        {
            "user_id": user.id,
            "name": user.display_name,
            "is_owner": room.owner_id == user.id,
            "joined_at": participant.joined_at,
        }
        for participant, user in rows
    ]


def is_participant(db: Session, room_id: int, user_id: int) -> bool:
    return (
        db.query(ChatParticipant)
        .filter(
            ChatParticipant.room_id == room_id,
            ChatParticipant.user_id == user_id,
        )
        .first()
        is not None
    )


def add_participants(db: Session, room: ChatRoom, user_ids: List[int]):
    existing_user_ids = {
        row.user_id
        for row in (
            db.query(ChatParticipant.user_id)
            .filter(ChatParticipant.room_id == room.id)
            .all()
        )
    }
    new_user_ids = sorted(set(user_ids) - existing_user_ids)
    final_count = len(existing_user_ids) + len(new_user_ids)
    if final_count > MAX_CHAT_PARTICIPANTS:
        raise ValueError("A chat room can have up to 50 participants.")

    db.add_all(
        [
            ChatParticipant(room_id=room.id, user_id=user_id)
            for user_id in new_user_ids
        ]
    )
    if final_count > 2:
        room.room_type = ChatRoomType.GROUP.value
    if new_user_ids:
        mark_room_rotation_required(room)
    db.commit()
    db.refresh(room)
    return new_user_ids


def add_message(
    db: Session,
    room_id: int,
    user_id: int,
    content: Optional[str],
    file_id: Optional[int] = None,
    encryption_version: int = 0,
    ciphertext: Optional[str] = None,
    nonce: Optional[str] = None,
    key_version: Optional[int] = None,
    client_message_id: Optional[str] = None,
):
    if client_message_id is not None:
        existing_message = (
            db.query(Message)
            .filter(
                Message.room_id == room_id,
                Message.client_message_id == client_message_id,
            )
            .first()
        )
        if existing_message is not None:
            if (
                existing_message.user_id != user_id
                or existing_message.encryption_version != encryption_version
                or existing_message.ciphertext != ciphertext
                or existing_message.nonce != nonce
                or existing_message.key_version != key_version
                or existing_message.file_id != file_id
            ):
                raise MessageConflict(
                    "CLIENT_MESSAGE_ID_CONFLICT",
                    "client_message_id is already used by another payload",
                )
            return serialize_message(db, existing_message)

    if encryption_version == 1 and nonce is not None and key_version is not None:
        nonce_exists = (
            db.query(Message.id)
            .filter(
                Message.room_id == room_id,
                Message.key_version == key_version,
                Message.nonce == nonce,
            )
            .first()
            is not None
        )
        if nonce_exists:
            raise MessageConflict(
                "ENCRYPTION_NONCE_CONFLICT",
                "nonce is already used for this room key version",
            )

    message = Message(
        room_id=room_id,
        user_id=user_id,
        content=content,
        file_id=file_id,
        encryption_version=encryption_version,
        ciphertext=ciphertext,
        nonce=nonce,
        key_version=key_version,
        client_message_id=client_message_id,
    )
    try:
        db.add(message)
        db.flush()
        participant_ids = [
            row.user_id
            for row in (
                db.query(ChatParticipant.user_id)
                .filter(ChatParticipant.room_id == room_id)
                .all()
            )
        ]
        db.add_all(
            [
                MessageReadStatus(
                    message_id=message.id,
                    user_id=participant_id,
                    is_read=participant_id == user_id,
                )
                for participant_id in participant_ids
            ]
        )
        room = get_chat_room(db, room_id)
        if room is not None:
            room.updated_at = func.now()
        db.commit()
        db.refresh(message)
        return serialize_message(db, message)
    except IntegrityError as exc:
        db.rollback()
        if client_message_id is not None:
            existing_message = (
                db.query(Message)
                .filter(
                    Message.room_id == room_id,
                    Message.client_message_id == client_message_id,
                )
                .first()
            )
            if (
                existing_message is not None
                and existing_message.user_id == user_id
                and existing_message.encryption_version == encryption_version
                and existing_message.ciphertext == ciphertext
                and existing_message.nonce == nonce
                and existing_message.key_version == key_version
                and existing_message.file_id == file_id
            ):
                return serialize_message(db, existing_message)
        raise MessageConflict(
            "MESSAGE_ENCRYPTION_CONFLICT",
            "client_message_id or nonce is already used by another payload"
        ) from exc
    except Exception:
        db.rollback()
        raise


def get_messages(db: Session, room_id: int, limit: int = 50, offset: int = 0):
    messages = (
        db.query(Message)
        .filter(Message.room_id == room_id)
        .order_by(Message.id.desc())
        .limit(limit)
        .offset(offset)
        .all()
    )
    messages.reverse()
    unread_counts = get_unread_count_map(db, [message.id for message in messages])
    return [
        {
            "id": message.id,
            "room_id": message.room_id,
            "user_id": message.user_id,
            "content": message.content,
            "file_id": message.file_id,
            "encryption_version": message.encryption_version,
            "ciphertext": message.ciphertext,
            "nonce": message.nonce,
            "key_version": message.key_version,
            "client_message_id": message.client_message_id,
            "created_at": message.created_at,
            "unread_count": unread_counts.get(message.id, 0),
        }
        for message in messages
    ]


def mark_messages_as_read(
    db: Session,
    room_id: int,
    user_id: int,
    last_read_message_id: int,
):
    target_message = (
        db.query(Message)
        .filter(Message.id == last_read_message_id, Message.room_id == room_id)
        .first()
    )
    if target_message is None:
        return None

    message_ids = [
        row.id
        for row in (
            db.query(Message.id)
            .join(
                MessageReadStatus,
                MessageReadStatus.message_id == Message.id,
            )
            .filter(
                Message.room_id == room_id,
                Message.id <= last_read_message_id,
                MessageReadStatus.user_id == user_id,
            )
            .order_by(Message.id.asc())
            .all()
        )
    ]
    if message_ids:
        (
            db.query(MessageReadStatus)
            .filter(
                MessageReadStatus.user_id == user_id,
                MessageReadStatus.message_id.in_(message_ids),
                MessageReadStatus.is_read == False,
            )
            .update({"is_read": True}, synchronize_session=False)
        )
    db.commit()

    unread_counts = get_unread_count_map(db, message_ids)
    return {
        "room_id": room_id,
        "user_id": user_id,
        "last_read_message_id": last_read_message_id,
        "messages": [
            {
                "message_id": message_id,
                "unread_count": unread_counts.get(message_id, 0),
            }
            for message_id in message_ids
        ],
    }


def delete_message(db: Session, room_id: int, message_id: int, user_id: int):
    message = (
        db.query(Message)
        .filter(
            Message.id == message_id,
            Message.room_id == room_id,
            Message.user_id == user_id,
        )
        .first()
    )
    if message is None:
        return False
    db.delete(message)
    db.commit()
    return True


def _delete_participant_receipts(db: Session, room_id: int, user_id: int):
    room_message_ids = db.query(Message.id).filter(Message.room_id == room_id)
    (
        db.query(MessageReadStatus)
        .filter(
            MessageReadStatus.user_id == user_id,
            MessageReadStatus.message_id.in_(room_message_ids),
        )
        .delete(synchronize_session=False)
    )


def remove_participant(db: Session, room: ChatRoom, user_id: int):
    participant = (
        db.query(ChatParticipant)
        .filter(
            ChatParticipant.room_id == room.id,
            ChatParticipant.user_id == user_id,
        )
        .first()
    )
    if participant is None:
        return False
    _delete_participant_receipts(db, room.id, user_id)
    db.delete(participant)
    mark_room_rotation_required(room)
    db.commit()
    return True


def leave_chat_room(db: Session, room: ChatRoom, user_id: int):
    participant = (
        db.query(ChatParticipant)
        .filter(
            ChatParticipant.room_id == room.id,
            ChatParticipant.user_id == user_id,
        )
        .first()
    )
    if participant is None:
        return False

    _delete_participant_receipts(db, room.id, user_id)
    db.delete(participant)
    db.flush()
    remaining = (
        db.query(ChatParticipant)
        .filter(ChatParticipant.room_id == room.id)
        .order_by(ChatParticipant.joined_at.asc(), ChatParticipant.user_id.asc())
        .all()
    )
    if not remaining:
        db.delete(room)
    elif room.owner_id == user_id:
        room.owner_id = remaining[0].user_id
    if remaining:
        mark_room_rotation_required(room)
    db.commit()
    return True


def rename_chat_room(db: Session, room: ChatRoom, title: str):
    room.title = title.strip()
    db.commit()
    db.refresh(room)
    return room


def update_chat_notice(db: Session, room: ChatRoom, notice: Optional[str]):
    room.notice = notice.strip() if notice and notice.strip() else None
    db.commit()
    db.refresh(room)
    return room


def toggle_chat_room_pin(db: Session, room_id: int, user_id: int):
    participant = (
        db.query(ChatParticipant)
        .filter(
            ChatParticipant.room_id == room_id,
            ChatParticipant.user_id == user_id,
        )
        .first()
    )
    if participant is None:
        return None
    participant.is_pinned = not participant.is_pinned
    db.commit()
    db.refresh(participant)
    return participant


def get_chat_room_files(db: Session, room_id: int):
    from app.models.file import File

    return (
        db.query(File)
        .join(Message, Message.file_id == File.id)
        .filter(Message.room_id == room_id, Message.file_id.isnot(None))
        .order_by(File.created_at.desc())
        .all()
    )
