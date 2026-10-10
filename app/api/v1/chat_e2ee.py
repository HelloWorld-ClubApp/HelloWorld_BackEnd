import json
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File as UploadBody, Form, HTTPException, Path, Request, UploadFile
from fastapi.encoders import jsonable_encoder
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.dependencies import get_current_user_async
from app.core.database import get_async_db
from app.core.enum.chat import ChatEncryptionMode, ChatEncryptionState
from app.core.file_paths import MAX_UPLOAD_SIZE
from app.crud import crud_chat, crud_chat_e2ee
from app.models.chat import ChatRoom
from app.models.file import File
from app.models.user import User
from app.schemas.chat_e2ee import (
    AES_GCM_NONCE_BYTES,
    DeviceKeyResponse,
    DeviceKeyUpsert,
    E2EEStatusResponse,
    EncryptedFileResponse,
    RoomDeviceKeyResponse,
    RoomKeyCommitRequest,
    RoomKeyEnvelopeResponse,
    validate_base64_bytes,
)
from app.services import storage_service
from app.services.chat_event_broker import chat_event_broker


router = APIRouter()


def _event_json(event_type: str, data) -> str:
    return json.dumps(
        jsonable_encoder({"type": event_type, "data": data}),
        ensure_ascii=False,
    )


def _encrypted_file_response(file_obj: File, room_id: int, base_url: str):
    return {
        "file_id": file_obj.id,
        "room_id": room_id,
        "encryption_version": file_obj.encryption_version,
        "key_version": file_obj.key_version,
        "nonce": file_obj.encryption_nonce,
        "client_file_id": file_obj.client_file_id,
        "file_size": file_obj.file_size,
        "file_url": file_obj.file_url,
        "download_url": f"{base_url}/api/v1/files/{file_obj.id}/download",
    }


def _get_participant_room(db: Session, room_id: int, user_id: int) -> ChatRoom:
    room = crud_chat.get_chat_room(db, room_id)
    if room is None:
        raise HTTPException(status_code=404, detail="Chat room not found.")
    if not crud_chat.is_participant(db, room_id, user_id):
        raise HTTPException(status_code=403, detail="Only current room participants may access E2EE data.")
    return room


def _get_owned_room(db: Session, room_id: int, user_id: int) -> ChatRoom:
    room = _get_participant_room(db, room_id, user_id)
    if room.owner_id != user_id:
        raise HTTPException(status_code=403, detail="Only the room owner may manage E2EE keys.")
    return room


def _raise_conflict(exc: crud_chat_e2ee.E2EEConflict) -> None:
    raise HTTPException(status_code=409, detail=exc.as_detail()) from exc


def _get_user_room_state_events(db: Session, user_id: int):
    return [
        (
            room.id,
            _event_json(
                "E2EE_STATE_UPDATED",
                crud_chat_e2ee.serialize_room_status(db, room),
            ),
        )
        for room in crud_chat_e2ee.get_user_e2ee_rooms(db, user_id)
    ]


@router.get("/e2ee/devices", response_model=List[DeviceKeyResponse])
async def get_my_device_keys(
    include_revoked: bool = False,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    return await db.run_sync(
        lambda sync_db: [
            crud_chat_e2ee.serialize_device_key(device_key)
            for device_key in crud_chat_e2ee.get_user_device_keys(
                sync_db,
                current_user.id,
                active_only=not include_revoked,
            )
        ]
    )


@router.put("/e2ee/devices/{device_id}", response_model=DeviceKeyResponse)
async def register_device_key(
    data: DeviceKeyUpsert,
    device_id: str = Path(..., min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$"),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def register(sync_db: Session):
        device_key = crud_chat_e2ee.upsert_device_key(
            sync_db,
            user_id=current_user.id,
            device_id=device_id,
            algorithm=data.algorithm.value,
            public_key=data.public_key,
        )
        return (
            crud_chat_e2ee.serialize_device_key(device_key),
            _get_user_room_state_events(sync_db, current_user.id),
        )

    device_data, events = await db.run_sync(register)
    for event_room_id, message in events:
        await chat_event_broker.publish(event_room_id, message)
    return device_data


@router.delete("/e2ee/devices/{device_id}", response_model=DeviceKeyResponse)
async def revoke_device_key(
    device_id: str = Path(..., min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$"),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def revoke(sync_db: Session):
        device_key = crud_chat_e2ee.revoke_device_key(
            sync_db,
            current_user.id,
            device_id,
        )
        if device_key is None:
            raise HTTPException(status_code=404, detail="Active device key not found.")
        return (
            crud_chat_e2ee.serialize_device_key(device_key),
            _get_user_room_state_events(sync_db, current_user.id),
        )

    device_data, events = await db.run_sync(revoke)
    for event_room_id, message in events:
        await chat_event_broker.publish(event_room_id, message)
    return device_data


@router.get("/{room_id}/e2ee/status", response_model=E2EEStatusResponse)
async def get_e2ee_status(
    room_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def get_status(sync_db: Session):
        room = _get_participant_room(sync_db, room_id, current_user.id)
        return crud_chat_e2ee.serialize_room_status(sync_db, room)

    return await db.run_sync(get_status)


@router.post("/{room_id}/e2ee/prepare", response_model=E2EEStatusResponse)
async def prepare_e2ee(
    room_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def prepare(sync_db: Session):
        room = _get_owned_room(sync_db, room_id, current_user.id)
        room = crud_chat_e2ee.prepare_room(sync_db, room)
        return crud_chat_e2ee.serialize_room_status(sync_db, room)

    status_data = await db.run_sync(prepare)
    await chat_event_broker.publish(
        room_id,
        _event_json("E2EE_STATE_UPDATED", status_data),
    )
    return status_data


@router.delete("/{room_id}/e2ee/prepare", response_model=E2EEStatusResponse)
async def cancel_e2ee_preparation(
    room_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def cancel(sync_db: Session):
        room = _get_owned_room(sync_db, room_id, current_user.id)
        try:
            room = crud_chat_e2ee.cancel_room_preparation(sync_db, room)
        except crud_chat_e2ee.E2EEConflict as exc:
            _raise_conflict(exc)
        return crud_chat_e2ee.serialize_room_status(sync_db, room)

    status_data = await db.run_sync(cancel)
    await chat_event_broker.publish(
        room_id,
        _event_json("E2EE_STATE_UPDATED", status_data),
    )
    return status_data


@router.get(
    "/{room_id}/e2ee/device-keys",
    response_model=List[RoomDeviceKeyResponse],
)
async def get_room_device_keys(
    room_id: int,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def get_keys(sync_db: Session):
        _get_participant_room(sync_db, room_id, current_user.id)
        return [
            {
                **crud_chat_e2ee.serialize_device_key(device_key),
                "user_name": user.display_name,
            }
            for device_key, user in crud_chat_e2ee.get_room_active_device_keys(
                sync_db,
                room_id,
            )
        ]

    return await db.run_sync(get_keys)


@router.put("/{room_id}/e2ee/keys", response_model=E2EEStatusResponse)
async def commit_room_key(
    room_id: int,
    data: RoomKeyCommitRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def commit(sync_db: Session):
        room = _get_owned_room(sync_db, room_id, current_user.id)
        try:
            room = crud_chat_e2ee.commit_room_key(
                sync_db,
                room=room,
                creator_user_id=current_user.id,
                request=data,
            )
        except crud_chat_e2ee.E2EEConflict as exc:
            _raise_conflict(exc)
        return crud_chat_e2ee.serialize_room_status(sync_db, room)

    status_data = await db.run_sync(commit)
    await chat_event_broker.publish(
        room_id,
        _event_json("E2EE_KEY_UPDATED", status_data),
    )
    return status_data


@router.get(
    "/{room_id}/e2ee/key-envelopes",
    response_model=List[RoomKeyEnvelopeResponse],
)
async def get_my_room_key_envelopes(
    room_id: int,
    device_id: str,
    key_version: Optional[int] = None,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    def get_envelopes(sync_db: Session):
        _get_participant_room(sync_db, room_id, current_user.id)
        rows = crud_chat_e2ee.get_user_room_key_envelopes(
            sync_db,
            room_id=room_id,
            user_id=current_user.id,
            device_id=device_id,
            key_version=key_version,
        )
        return [
            crud_chat_e2ee.serialize_key_envelope(envelope, device_key)
            for envelope, device_key in rows
        ]

    return await db.run_sync(get_envelopes)


@router.post("/{room_id}/e2ee/files", response_model=EncryptedFileResponse)
async def upload_encrypted_file(
    request: Request,
    room_id: int,
    key_version: int = Form(..., gt=0),
    nonce: str = Form(...),
    client_file_id: UUID = Form(...),
    file: UploadFile = UploadBody(...),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async),
):
    try:
        validate_base64_bytes(
            nonce,
            field_name="nonce",
            exact_length=AES_GCM_NONCE_BYTES,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    client_file_id_value = str(client_file_id)
    base_url = str(request.base_url).rstrip("/")

    def preflight(sync_db: Session):
        room = _get_participant_room(sync_db, room_id, current_user.id)
        if not (
            room.encryption_mode == ChatEncryptionMode.E2EE.value
            and room.encryption_state == ChatEncryptionState.ACTIVE.value
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": room.encryption_state,
                    "message": "The E2EE room key is not active.",
                },
            )
        if key_version != room.current_key_version:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "STALE_KEY_VERSION",
                    "current_key_version": room.current_key_version,
                },
            )

        existing_file = (
            sync_db.query(File)
            .filter(
                File.chat_room_id == room_id,
                File.client_file_id == client_file_id_value,
            )
            .first()
        )
        if existing_file is not None:
            if (
                existing_file.key_version != key_version
                or existing_file.encryption_nonce != nonce
            ):
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "CLIENT_FILE_ID_CONFLICT",
                        "message": "client_file_id is already used by another payload.",
                    },
                )
            return _encrypted_file_response(existing_file, room_id, base_url)

        nonce_exists = (
            sync_db.query(File.id)
            .filter(
                File.chat_room_id == room_id,
                File.key_version == key_version,
                File.encryption_nonce == nonce,
            )
            .first()
            is not None
        )
        if nonce_exists:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "ENCRYPTION_NONCE_CONFLICT",
                    "message": "nonce is already used for this room key version.",
                },
            )
        return None

    current_user_id = current_user.id
    existing_response = await db.run_sync(preflight)
    if existing_response is not None:
        return existing_response
    await db.rollback()

    content = await file.read(MAX_UPLOAD_SIZE + 1)
    if len(content) > MAX_UPLOAD_SIZE:
        raise HTTPException(status_code=400, detail="Encrypted files up to 20MB are allowed.")
    if len(content) < 17:
        raise HTTPException(status_code=400, detail="Encrypted file payload is too short.")

    stored_file = await run_in_threadpool(
        storage_service.upload_bytes_to_storage,
        content=content,
        original_name=f"{client_file_id_value}.bin",
        content_type="application/octet-stream",
        folder=f"chat-e2ee/{room_id}",
    )

    def persist(sync_db: Session):
        file_obj = File(
            file_url=stored_file.file_url,
            file_type="application/octet-stream",
            file_size=len(content),
            original_name=f"{client_file_id_value}.bin",
            is_encrypted=True,
            encryption_version=1,
            encryption_nonce=nonce,
            key_version=key_version,
            chat_room_id=room_id,
            uploaded_by_user_id=current_user_id,
            client_file_id=client_file_id_value,
        )
        try:
            sync_db.add(file_obj)
            sync_db.commit()
            sync_db.refresh(file_obj)
            return _encrypted_file_response(file_obj, room_id, base_url), False
        except IntegrityError as exc:
            sync_db.rollback()
            conflicting_file = (
                sync_db.query(File)
                .filter(
                    File.chat_room_id == room_id,
                    File.client_file_id == client_file_id_value,
                )
                .first()
            )
            if (
                conflicting_file is not None
                and conflicting_file.key_version == key_version
                and conflicting_file.encryption_nonce == nonce
            ):
                return (
                    _encrypted_file_response(conflicting_file, room_id, base_url),
                    True,
                )
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "ENCRYPTED_FILE_CONFLICT",
                    "message": "client_file_id or nonce is already used.",
                },
            ) from exc
        except Exception:
            sync_db.rollback()
            raise

    try:
        response, duplicate = await db.run_sync(persist)
    except Exception:
        await run_in_threadpool(
            storage_service.delete_object_from_storage,
            stored_file.object_key,
        )
        raise

    if duplicate:
        await run_in_threadpool(
            storage_service.delete_object_from_storage,
            stored_file.object_key,
        )
    return response
