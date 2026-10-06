import json
from typing import List, Optional

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, get_user_from_access_token
from app.core.database import SessionLocal, get_db
from app.core.enum.chat import ChatEncryptionMode, ChatEncryptionState, ChatRoomType
from app.crud import crud_chat, crud_file
from app.models.chat import ChatRoom
from app.models.user import User
from app.schemas.chat import (
    ChatCloudFileResponse,
    ChatNoticeUpdate,
    ChatParticipantAddRequest,
    ChatParticipantResponse,
    ChatReadRequest,
    ChatReadResponse,
    ChatRoomCreate,
    ChatRoomResponse,
    ChatRoomUpdate,
    MessageCreate,
    MessageResponse,
)
from app.services import chat_service
from app.utils.ws_manager import manager


router = APIRouter()


def _event_json(event_type: str, data) -> str:
    return json.dumps(
        jsonable_encoder({"type": event_type, "data": data}),
        ensure_ascii=False,
    )


def _validate_message_for_room(
    db: Session,
    room: ChatRoom,
    data: MessageCreate,
) -> None:
    if room.encryption_mode == ChatEncryptionMode.PLAINTEXT.value:
        if data.encryption_version != 0:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "PLAINTEXT_ROOM",
                    "message": "Encrypted payloads require an E2EE room.",
                },
            )
    else:
        if room.encryption_state != ChatEncryptionState.ACTIVE.value:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": room.encryption_state,
                    "message": "The room cannot accept messages until its E2EE key is ready.",
                    "current_key_version": room.current_key_version,
                },
            )
        if data.encryption_version != 1:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "E2EE_REQUIRED",
                    "message": "Plaintext messages are not allowed in an E2EE room.",
                },
            )
        if data.key_version != room.current_key_version:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "STALE_KEY_VERSION",
                    "message": "Encrypt with the room's current key version.",
                    "current_key_version": room.current_key_version,
                },
            )

    if data.file_id is None:
        return
    file_obj = crud_file.get_file_by_id(db, data.file_id)
    if file_obj is None:
        raise HTTPException(status_code=404, detail="Attached file not found.")
    if room.encryption_mode == ChatEncryptionMode.E2EE.value:
        if not (
            file_obj.is_encrypted
            and file_obj.chat_room_id == room.id
            and file_obj.encryption_version == data.encryption_version
            and file_obj.key_version == data.key_version
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "INVALID_ENCRYPTED_FILE",
                    "message": "Use an encrypted file uploaded for this room and key version.",
                },
            )
    elif file_obj.is_encrypted:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "ENCRYPTED_FILE_IN_PLAINTEXT_ROOM",
                "message": "Encrypted chat files cannot be attached to plaintext rooms.",
            },
        )


def _create_message(
    db: Session,
    room: ChatRoom,
    user_id: int,
    data: MessageCreate,
):
    _validate_message_for_room(db, room, data)
    try:
        return crud_chat.add_message(
            db,
            room_id=room.id,
            user_id=user_id,
            content=data.content,
            file_id=data.file_id,
            encryption_version=data.encryption_version,
            ciphertext=data.ciphertext,
            nonce=data.nonce,
            key_version=data.key_version,
            client_message_id=(
                str(data.client_message_id) if data.client_message_id is not None else None
            ),
        )
    except crud_chat.MessageConflict as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc


def _get_participant_room(db: Session, room_id: int, user_id: int) -> ChatRoom:
    room = crud_chat.get_chat_room(db, room_id)
    if room is None:
        raise HTTPException(status_code=404, detail="채팅방을 찾을 수 없습니다.")
    if not crud_chat.is_participant(db, room_id, user_id):
        raise HTTPException(status_code=403, detail="채팅방 참여자만 접근할 수 있습니다.")
    return room


def _get_owned_room(db: Session, room_id: int, user_id: int) -> ChatRoom:
    room = _get_participant_room(db, room_id, user_id)
    if room.owner_id != user_id:
        raise HTTPException(status_code=403, detail="채팅방 방장만 수행할 수 있습니다.")
    return room


def _validate_invited_users(db: Session, user_ids: List[int]):
    unique_user_ids = set(user_ids)
    eligible_user_ids = crud_chat.get_eligible_user_ids(db, list(unique_user_ids))
    invalid_user_ids = sorted(unique_user_ids - eligible_user_ids)
    if invalid_user_ids:
        raise HTTPException(
            status_code=400,
            detail={
                "message": "초대할 수 없는 사용자 ID가 포함되어 있습니다.",
                "user_ids": invalid_user_ids,
            },
        )


@router.get("", response_model=List[ChatRoomResponse], summary="내 채팅방 목록 조회")
@router.get("/", response_model=List[ChatRoomResponse], include_in_schema=False)
def get_my_chat_rooms(
    room_type: Optional[ChatRoomType] = Query(None, description="PRIVATE 또는 GROUP"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return crud_chat.get_user_rooms(db, current_user.id, room_type=room_type)


@router.post("", response_model=ChatRoomResponse, status_code=status.HTTP_201_CREATED, summary="채팅방 생성")
@router.post("/", response_model=ChatRoomResponse, status_code=status.HTTP_201_CREATED, include_in_schema=False)
def create_room(
    data: ChatRoomCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    user_ids = sorted(set(data.user_ids + [current_user.id]))
    if len(user_ids) < 2:
        raise HTTPException(status_code=400, detail="본인 외에 한 명 이상 초대해야 합니다.")
    if len(user_ids) > crud_chat.MAX_CHAT_PARTICIPANTS:
        raise HTTPException(status_code=400, detail="채팅방은 최대 50명까지 참여할 수 있습니다.")
    _validate_invited_users(db, user_ids)

    if len(user_ids) == 2:
        existing_room = crud_chat.get_existing_private_room(
            db,
            user_ids,
            encryption_mode=data.encryption_mode,
        )
        if existing_room is not None:
            return crud_chat.serialize_room(db, existing_room, current_user.id)

    room = crud_chat.create_chat_room(
        db,
        title=data.title,
        user_ids=user_ids,
        owner_id=current_user.id,
        encryption_mode=data.encryption_mode,
    )
    return crud_chat.serialize_room(db, room, current_user.id)


@router.get(
    "/{room_id}/participants",
    response_model=List[ChatParticipantResponse],
    summary="채팅방 참여자 조회",
)
def get_participants(
    room_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _get_participant_room(db, room_id, current_user.id)
    return crud_chat.get_room_participants(db, room_id)


@router.post(
    "/{room_id}/participants",
    response_model=ChatRoomResponse,
    summary="채팅방 참여자 초대",
)
async def invite_participants(
    room_id: int,
    data: ChatParticipantAddRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    room = _get_participant_room(db, room_id, current_user.id)
    if (
        room.encryption_mode == ChatEncryptionMode.E2EE.value
        and room.owner_id != current_user.id
    ):
        raise HTTPException(
            status_code=403,
            detail="Only the room owner may invite participants to an E2EE room.",
        )
    _validate_invited_users(db, data.user_ids)
    try:
        added_user_ids = crud_chat.add_participants(db, room, data.user_ids)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    room_data = crud_chat.serialize_room(db, room, current_user.id)
    await manager.broadcast(
        _event_json(
            "PARTICIPANTS_UPDATED",
            {"room_id": room_id, "added_user_ids": added_user_ids, "removed_user_id": None},
        ),
        room_id,
    )
    return room_data


@router.delete("/{room_id}/participants/{user_id}", summary="채팅방 참여자 강퇴")
async def kick_participant(
    room_id: int,
    user_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    room = _get_owned_room(db, room_id, current_user.id)
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="방장은 강퇴할 수 없습니다. 채팅방 나가기를 사용하세요.")
    if not crud_chat.remove_participant(db, room, user_id):
        raise HTTPException(status_code=404, detail="채팅방 참여자를 찾을 수 없습니다.")

    await manager.broadcast(
        _event_json(
            "PARTICIPANTS_UPDATED",
            {"room_id": room_id, "added_user_ids": [], "removed_user_id": user_id},
        ),
        room_id,
    )
    await manager.disconnect_user(room_id, user_id)
    return {"message": "참여자를 강퇴했습니다.", "user_id": user_id}


@router.patch("/{room_id}", response_model=ChatRoomResponse, summary="채팅방 이름 변경")
async def rename_room(
    room_id: int,
    data: ChatRoomUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    room = _get_owned_room(db, room_id, current_user.id)
    room = crud_chat.rename_chat_room(db, room, data.title)
    room_data = crud_chat.serialize_room(db, room, current_user.id)
    await manager.broadcast(_event_json("ROOM_UPDATED", room_data), room_id)
    return room_data


@router.put("/{room_id}/notice", response_model=ChatRoomResponse, summary="채팅방 공지 설정/해제")
async def update_notice(
    room_id: int,
    data: ChatNoticeUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    room = _get_owned_room(db, room_id, current_user.id)
    room = crud_chat.update_chat_notice(db, room, data.notice)
    room_data = crud_chat.serialize_room(db, room, current_user.id)
    await manager.broadcast(_event_json("NOTICE_UPDATED", room_data), room_id)
    return room_data


@router.post("/{room_id}/messages", response_model=MessageResponse, summary="채팅 메시지 전송")
async def send_message(
    room_id: int,
    data: MessageCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    room = _get_participant_room(db, room_id, current_user.id)
    message = _create_message(db, room, current_user.id, data)
    message_response = MessageResponse.model_validate(message)
    await manager.broadcast(
        _event_json("NEW_MESSAGE", message_response.model_dump(mode="json")),
        room_id,
    )
    return message_response


@router.get("/{room_id}/messages", response_model=List[MessageResponse], summary="채팅방 메시지 조회")
def get_messages(
    room_id: int,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _get_participant_room(db, room_id, current_user.id)
    return crud_chat.get_messages(db, room_id, limit, offset)


@router.post("/{room_id}/read", response_model=ChatReadResponse, summary="메시지 읽음 처리")
async def mark_messages_read(
    room_id: int,
    data: ChatReadRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _get_participant_room(db, room_id, current_user.id)
    result = crud_chat.mark_messages_as_read(
        db,
        room_id=room_id,
        user_id=current_user.id,
        last_read_message_id=data.last_read_message_id,
    )
    if result is None:
        raise HTTPException(status_code=404, detail="해당 채팅방의 메시지를 찾을 수 없습니다.")
    await manager.broadcast(_event_json("READ_UPDATE", result), room_id)
    return result


def _get_websocket_token(websocket: WebSocket) -> Optional[str]:
    authorization = websocket.headers.get("authorization")
    if authorization and authorization.lower().startswith("bearer "):
        return authorization.split(" ", 1)[1].strip()
    return websocket.query_params.get("token")


async def _handle_websocket(
    websocket: WebSocket,
    room_id: int,
    claimed_user_id: Optional[int] = None,
):
    db = SessionLocal()
    connected = False
    try:
        token = _get_websocket_token(websocket)
        user = get_user_from_access_token(db, token) if token else None
        if user is None:
            await websocket.close(code=4401)
            return
        authenticated_user_id = int(user.id)
        if claimed_user_id is not None and claimed_user_id != authenticated_user_id:
            await websocket.close(code=4403)
            return
        if not crud_chat.is_participant(db, room_id, authenticated_user_id):
            await websocket.close(code=4403)
            return

        await manager.connect(websocket, room_id, authenticated_user_id)
        connected = True

        while True:
            try:
                raw_event = await websocket.receive_text()
                event = json.loads(raw_event)
                event_type = event.get("type")
                payload = event.get("data") or {}

                if not crud_chat.is_participant(db, room_id, authenticated_user_id):
                    await websocket.close(code=4403)
                    break

                if event_type == "NEW_MESSAGE":
                    message_in = MessageCreate.model_validate(payload)
                    room = crud_chat.get_chat_room(db, room_id)
                    if room is None:
                        await websocket.close(code=4404)
                        break
                    message = _create_message(
                        db,
                        room,
                        authenticated_user_id,
                        message_in,
                    )
                    message_response = MessageResponse.model_validate(message)
                    await manager.broadcast(
                        _event_json(
                            "NEW_MESSAGE",
                            message_response.model_dump(mode="json"),
                        ),
                        room_id,
                    )
                elif event_type == "READ_UPDATE":
                    read_in = ChatReadRequest.model_validate(payload)
                    result = crud_chat.mark_messages_as_read(
                        db,
                        room_id=room_id,
                        user_id=authenticated_user_id,
                        last_read_message_id=read_in.last_read_message_id,
                    )
                    if result is None:
                        await websocket.send_text(
                            _event_json("ERROR", {"message": "해당 채팅방의 메시지를 찾을 수 없습니다."})
                        )
                        continue
                    await manager.broadcast(_event_json("READ_UPDATE", result), room_id)
                else:
                    await websocket.send_text(
                        _event_json("ERROR", {"message": "지원하지 않는 이벤트 타입입니다."})
                    )
            except (json.JSONDecodeError, ValidationError) as exc:
                await websocket.send_text(
                    _event_json("ERROR", {"message": "잘못된 이벤트 형식입니다.", "detail": str(exc)})
                )
            except HTTPException as exc:
                await websocket.send_text(
                    _event_json(
                        "ERROR",
                        {"status_code": exc.status_code, "detail": exc.detail},
                    )
                )
    except WebSocketDisconnect:
        pass
    finally:
        if connected:
            manager.disconnect(websocket, room_id)
        db.close()


@router.websocket("/ws/{room_id}")
async def websocket_endpoint(websocket: WebSocket, room_id: int):
    await _handle_websocket(websocket, room_id)


@router.websocket("/ws/{room_id}/{user_id}")
async def legacy_websocket_endpoint(websocket: WebSocket, room_id: int, user_id: int):
    await _handle_websocket(websocket, room_id, claimed_user_id=user_id)


@router.delete("/{room_id}/messages/{message_id}", summary="메시지 삭제")
async def delete_message(
    room_id: int,
    message_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _get_participant_room(db, room_id, current_user.id)
    if not crud_chat.delete_message(db, room_id, message_id, current_user.id):
        raise HTTPException(status_code=403, detail="메시지를 삭제할 권한이 없거나 찾을 수 없습니다.")
    await manager.broadcast(
        _event_json("DELETE_MESSAGE", {"room_id": room_id, "message_id": message_id}),
        room_id,
    )
    return {"message": "메시지가 삭제되었습니다."}


@router.delete("/{room_id}/participants", summary="채팅방 나가기")
async def leave_room(
    room_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    room = _get_participant_room(db, room_id, current_user.id)
    if not crud_chat.leave_chat_room(db, room, current_user.id):
        raise HTTPException(status_code=404, detail="채팅방 참여 정보를 찾을 수 없습니다.")
    await manager.broadcast(
        _event_json(
            "PARTICIPANTS_UPDATED",
            {"room_id": room_id, "added_user_ids": [], "removed_user_id": current_user.id},
        ),
        room_id,
    )
    await manager.disconnect_user(room_id, current_user.id, code=1000)
    return {"message": "채팅방에서 나갔습니다."}


@router.patch("/{room_id}/pin", summary="채팅방 상단 고정/해제")
def toggle_pin(
    room_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    participant = crud_chat.toggle_chat_room_pin(db, room_id, current_user.id)
    if participant is None:
        raise HTTPException(status_code=404, detail="채팅방 참여 정보를 찾을 수 없습니다.")
    return {"message": "고정 상태가 변경되었습니다.", "is_pinned": participant.is_pinned}


@router.get(
    "/{room_id}/files",
    response_model=List[ChatCloudFileResponse],
    summary="채팅방 클라우드 파일 목록 조회",
)
def get_chat_files(
    room_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _get_participant_room(db, room_id, current_user.id)
    return chat_service.get_chat_cloud_files_service(db=db, room_id=room_id)
