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
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user_async, get_user_from_access_token
from app.core.database import AsyncSessionLocal, get_async_db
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
from app.services.chat_event_broker import chat_event_broker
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
async def get_my_chat_rooms(
    room_type: Optional[ChatRoomType] = Query(None, description="PRIVATE 또는 GROUP"),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    return await db.run_sync(
        lambda sync_db: crud_chat.get_user_rooms(
            sync_db,
            current_user.id,
            room_type=room_type,
        )
    )


@router.post("", response_model=ChatRoomResponse, status_code=status.HTTP_201_CREATED, summary="채팅방 생성")
@router.post("/", response_model=ChatRoomResponse, status_code=status.HTTP_201_CREATED, include_in_schema=False)
async def create_room(
    data: ChatRoomCreate,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    user_ids = sorted(set(data.user_ids + [current_user.id]))
    if len(user_ids) < 2:
        raise HTTPException(status_code=400, detail="본인 외에 한 명 이상 초대해야 합니다.")
    if len(user_ids) > crud_chat.MAX_CHAT_PARTICIPANTS:
        raise HTTPException(status_code=400, detail="채팅방은 최대 50명까지 참여할 수 있습니다.")
    def create(sync_db: Session):
        _validate_invited_users(sync_db, user_ids)
        if len(user_ids) == 2:
            existing_room = crud_chat.get_existing_private_room(
                sync_db,
                user_ids,
                encryption_mode=data.encryption_mode,
            )
            if existing_room is not None:
                return crud_chat.serialize_room(
                    sync_db,
                    existing_room,
                    current_user.id,
                )

        room = crud_chat.create_chat_room(
            sync_db,
            title=data.title,
            user_ids=user_ids,
            owner_id=current_user.id,
            encryption_mode=data.encryption_mode,
        )
        return crud_chat.serialize_room(sync_db, room, current_user.id)

    return await db.run_sync(create)


@router.get(
    "/{room_id}/participants",
    response_model=List[ChatParticipantResponse],
    summary="채팅방 참여자 조회",
)
async def get_participants(
    room_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def get_rows(sync_db: Session):
        _get_participant_room(sync_db, room_id, current_user.id)
        return crud_chat.get_room_participants(sync_db, room_id)

    return await db.run_sync(get_rows)


@router.post(
    "/{room_id}/participants",
    response_model=ChatRoomResponse,
    summary="채팅방 참여자 초대",
)
async def invite_participants(
    room_id: int,
    data: ChatParticipantAddRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def invite(sync_db: Session):
        room = _get_participant_room(sync_db, room_id, current_user.id)
        if (
            room.encryption_mode == ChatEncryptionMode.E2EE.value
            and room.owner_id != current_user.id
        ):
            raise HTTPException(
                status_code=403,
                detail="Only the room owner may invite participants to an E2EE room.",
            )
        _validate_invited_users(sync_db, data.user_ids)
        try:
            added_user_ids = crud_chat.add_participants(sync_db, room, data.user_ids)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return (
            crud_chat.serialize_room(sync_db, room, current_user.id),
            added_user_ids,
        )

    room_data, added_user_ids = await db.run_sync(invite)
    await chat_event_broker.publish(
        room_id,
        _event_json(
            "PARTICIPANTS_UPDATED",
            {"room_id": room_id, "added_user_ids": added_user_ids, "removed_user_id": None},
        ),
    )
    return room_data


@router.delete("/{room_id}/participants/{user_id}", summary="채팅방 참여자 강퇴")
async def kick_participant(
    room_id: int,
    user_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="방장은 강퇴할 수 없습니다. 채팅방 나가기를 사용하세요.")

    def kick(sync_db: Session):
        room = _get_owned_room(sync_db, room_id, current_user.id)
        if not crud_chat.remove_participant(sync_db, room, user_id):
            raise HTTPException(status_code=404, detail="채팅방 참여자를 찾을 수 없습니다.")

    await db.run_sync(kick)
    await chat_event_broker.publish(
        room_id,
        _event_json(
            "PARTICIPANTS_UPDATED",
            {"room_id": room_id, "added_user_ids": [], "removed_user_id": user_id},
        ),
    )
    await chat_event_broker.disconnect_user(room_id, user_id)
    return {"message": "참여자를 강퇴했습니다.", "user_id": user_id}


@router.patch("/{room_id}", response_model=ChatRoomResponse, summary="채팅방 이름 변경")
async def rename_room(
    room_id: int,
    data: ChatRoomUpdate,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def rename(sync_db: Session):
        room = _get_owned_room(sync_db, room_id, current_user.id)
        room = crud_chat.rename_chat_room(sync_db, room, data.title)
        return crud_chat.serialize_room(sync_db, room, current_user.id)

    room_data = await db.run_sync(rename)
    await chat_event_broker.publish(
        room_id,
        _event_json("ROOM_UPDATED", room_data),
    )
    return room_data


@router.put("/{room_id}/notice", response_model=ChatRoomResponse, summary="채팅방 공지 설정/해제")
async def update_notice(
    room_id: int,
    data: ChatNoticeUpdate,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def update(sync_db: Session):
        room = _get_owned_room(sync_db, room_id, current_user.id)
        room = crud_chat.update_chat_notice(sync_db, room, data.notice)
        return crud_chat.serialize_room(sync_db, room, current_user.id)

    room_data = await db.run_sync(update)
    await chat_event_broker.publish(
        room_id,
        _event_json("NOTICE_UPDATED", room_data),
    )
    return room_data


@router.post("/{room_id}/messages", response_model=MessageResponse, summary="채팅 메시지 전송")
async def send_message(
    room_id: int,
    data: MessageCreate,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def create(sync_db: Session):
        room = _get_participant_room(sync_db, room_id, current_user.id)
        message = _create_message(sync_db, room, current_user.id, data)
        return MessageResponse.model_validate(message)

    message_response = await db.run_sync(create)
    await chat_event_broker.publish(
        room_id,
        _event_json("NEW_MESSAGE", message_response.model_dump(mode="json")),
    )
    return message_response


@router.get("/{room_id}/messages", response_model=List[MessageResponse], summary="채팅방 메시지 조회")
async def get_messages(
    room_id: int,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def get_rows(sync_db: Session):
        _get_participant_room(sync_db, room_id, current_user.id)
        return crud_chat.get_messages(sync_db, room_id, limit, offset)

    return await db.run_sync(get_rows)


@router.post("/{room_id}/read", response_model=ChatReadResponse, summary="메시지 읽음 처리")
async def mark_messages_read(
    room_id: int,
    data: ChatReadRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def mark(sync_db: Session):
        _get_participant_room(sync_db, room_id, current_user.id)
        return crud_chat.mark_messages_as_read(
            sync_db,
            room_id=room_id,
            user_id=current_user.id,
            last_read_message_id=data.last_read_message_id,
        )

    result = await db.run_sync(mark)
    if result is None:
        raise HTTPException(status_code=404, detail="해당 채팅방의 메시지를 찾을 수 없습니다.")
    await chat_event_broker.publish(
        room_id,
        _event_json("READ_UPDATE", result),
    )
    return result


def _get_websocket_token(websocket: WebSocket) -> Optional[str]:
    authorization = websocket.headers.get("authorization")
    if authorization and authorization.lower().startswith("bearer "):
        return authorization.split(" ", 1)[1].strip()
    return websocket.query_params.get("token")


async def _run_websocket_db(operation):
    async with AsyncSessionLocal() as db:
        return await db.run_sync(operation)


async def _handle_websocket(
    websocket: WebSocket,
    room_id: int,
    claimed_user_id: Optional[int] = None,
):
    connected = False
    try:
        token = _get_websocket_token(websocket)

        def authenticate(sync_db: Session):
            user = get_user_from_access_token(sync_db, token) if token else None
            return int(user.id) if user is not None else None

        authenticated_user_id = await _run_websocket_db(authenticate)
        if authenticated_user_id is None:
            await websocket.close(code=4401)
            return
        if claimed_user_id is not None and claimed_user_id != authenticated_user_id:
            await websocket.close(code=4403)
            return
        is_participant = await _run_websocket_db(
            lambda sync_db: crud_chat.is_participant(
                sync_db,
                room_id,
                authenticated_user_id,
            )
        )
        if not is_participant:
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

                is_participant = await _run_websocket_db(
                    lambda sync_db: crud_chat.is_participant(
                        sync_db,
                        room_id,
                        authenticated_user_id,
                    )
                )
                if not is_participant:
                    await websocket.close(code=4403)
                    break

                if event_type == "NEW_MESSAGE":
                    message_in = MessageCreate.model_validate(payload)

                    def create(sync_db: Session):
                        room = crud_chat.get_chat_room(sync_db, room_id)
                        if room is None:
                            return None
                        message = _create_message(
                            sync_db,
                            room,
                            authenticated_user_id,
                            message_in,
                        )
                        return MessageResponse.model_validate(message)

                    message_response = await _run_websocket_db(create)
                    if message_response is None:
                        await websocket.close(code=4404)
                        break
                    await chat_event_broker.publish(
                        room_id,
                        _event_json(
                            "NEW_MESSAGE",
                            message_response.model_dump(mode="json"),
                        ),
                    )
                elif event_type == "READ_UPDATE":
                    read_in = ChatReadRequest.model_validate(payload)
                    result = await _run_websocket_db(
                        lambda sync_db: crud_chat.mark_messages_as_read(
                            sync_db,
                            room_id=room_id,
                            user_id=authenticated_user_id,
                            last_read_message_id=read_in.last_read_message_id,
                        )
                    )
                    if result is None:
                        await websocket.send_text(
                            _event_json("ERROR", {"message": "해당 채팅방의 메시지를 찾을 수 없습니다."})
                        )
                        continue
                    await chat_event_broker.publish(
                        room_id,
                        _event_json("READ_UPDATE", result),
                    )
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
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def delete(sync_db: Session):
        _get_participant_room(sync_db, room_id, current_user.id)
        if not crud_chat.delete_message(
            sync_db,
            room_id,
            message_id,
            current_user.id,
        ):
            raise HTTPException(
                status_code=403,
                detail="메시지를 삭제할 권한이 없거나 찾을 수 없습니다.",
            )

    await db.run_sync(delete)
    await chat_event_broker.publish(
        room_id,
        _event_json("DELETE_MESSAGE", {"room_id": room_id, "message_id": message_id}),
    )
    return {"message": "메시지가 삭제되었습니다."}


@router.delete("/{room_id}/participants", summary="채팅방 나가기")
async def leave_room(
    room_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def leave(sync_db: Session):
        room = _get_participant_room(sync_db, room_id, current_user.id)
        if not crud_chat.leave_chat_room(sync_db, room, current_user.id):
            raise HTTPException(
                status_code=404,
                detail="채팅방 참여 정보를 찾을 수 없습니다.",
            )

    await db.run_sync(leave)
    await chat_event_broker.publish(
        room_id,
        _event_json(
            "PARTICIPANTS_UPDATED",
            {"room_id": room_id, "added_user_ids": [], "removed_user_id": current_user.id},
        ),
    )
    await chat_event_broker.disconnect_user(room_id, current_user.id, code=1000)
    return {"message": "채팅방에서 나갔습니다."}


@router.patch("/{room_id}/pin", summary="채팅방 상단 고정/해제")
async def toggle_pin(
    room_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def toggle(sync_db: Session):
        participant = crud_chat.toggle_chat_room_pin(
            sync_db,
            room_id,
            current_user.id,
        )
        return participant.is_pinned if participant is not None else None

    is_pinned = await db.run_sync(toggle)
    if is_pinned is None:
        raise HTTPException(status_code=404, detail="채팅방 참여 정보를 찾을 수 없습니다.")
    return {"message": "고정 상태가 변경되었습니다.", "is_pinned": is_pinned}


@router.get(
    "/{room_id}/files",
    response_model=List[ChatCloudFileResponse],
    summary="채팅방 클라우드 파일 목록 조회",
)
async def get_chat_files(
    room_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def get_files(sync_db: Session):
        _get_participant_room(sync_db, room_id, current_user.id)
        return chat_service.get_chat_cloud_files_service(
            db=sync_db,
            room_id=room_id,
        )

    return await db.run_sync(get_files)
