from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.dependencies import get_optional_current_user
from app.core.database import get_async_db, get_db
from app.core.file_paths import MAX_UPLOAD_SIZE, UPLOAD_DIR, UPLOAD_URL_PREFIX
from app.crud import crud_chat, crud_file
from app.models.user import User
from app.services import storage_service


router = APIRouter()
CHAT_FILE_RETENTION = timedelta(days=30)


def resolve_upload_path(file_url: str) -> Path:
    upload_root = Path(UPLOAD_DIR).resolve()
    normalized_url = file_url.replace("\\", "/").lstrip("/")
    upload_prefix = UPLOAD_URL_PREFIX.lstrip("/") + "/"
    relative_path = (
        normalized_url[len(upload_prefix):]
        if normalized_url.startswith(upload_prefix)
        else Path(normalized_url).name
    )
    file_path = Path(UPLOAD_DIR) / relative_path
    resolved_path = file_path.resolve()

    if resolved_path != upload_root and upload_root not in resolved_path.parents:
        raise HTTPException(status_code=400, detail="Invalid file path.")

    return resolved_path


@router.post("/upload", summary="Upload file")
async def upload_file(
    request: Request,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_async_db),
):
    content = await file.read()
    if len(content) > MAX_UPLOAD_SIZE:
        raise HTTPException(status_code=400, detail="Files up to 20MB are allowed.")

    original_name = storage_service.get_original_name(file.filename)
    file_type = file.content_type or "application/octet-stream"
    stored_file = await run_in_threadpool(
        storage_service.upload_bytes_to_storage,
        content=content,
        original_name=original_name,
        content_type=file_type,
        folder="uploads",
    )

    def persist(sync_db: Session):
        file_obj = crud_file.create_file(
            sync_db,
            url=stored_file.file_url,
            file_type=file_type,
            size=len(content),
            name=original_name,
        )
        return {"id": file_obj.id, "file_url": file_obj.file_url}

    try:
        file_data = await db.run_sync(persist)
    except Exception:
        await run_in_threadpool(
            storage_service.delete_object_from_storage,
            stored_file.object_key,
        )
        raise

    base_url = str(request.base_url).rstrip("/")
    file_absolute_url = (
        file_data["file_url"]
        if storage_service.is_remote_file_url(file_data["file_url"])
        else f"{base_url}{file_data['file_url']}"
    )
    return {
        "file_id": file_data["id"],
        "file_url": file_data["file_url"],
        "file_absolute_url": file_absolute_url,
        "download_url": f"/api/v1/files/{file_data['id']}/download",
        "download_absolute_url": f"{base_url}/api/v1/files/{file_data['id']}/download",
    }


@router.get(
    "/{file_id}/download",
    summary="Download file",
    openapi_extra={"security": [{}]},
)
def download_file(
    file_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    file_obj = crud_file.get_file_by_id(db, file_id)
    if not file_obj:
        raise HTTPException(status_code=404, detail="File not found.")

    if file_obj.chat_room_id is not None:
        if current_user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication is required to download chat files.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not crud_chat.is_participant(db, file_obj.chat_room_id, current_user.id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only current chat room participants may download this file.",
            )

        created_at = file_obj.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) > created_at + CHAT_FILE_RETENTION:
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail="This chat file has expired.",
            )

    if storage_service.is_remote_file_url(file_obj.file_url):
        return RedirectResponse(
            url=storage_service.add_download_query(
                file_obj.file_url,
                file_obj.original_name,
            )
        )

    file_path = resolve_upload_path(file_obj.file_url)
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="File does not exist on server.")

    return FileResponse(
        path=file_path,
        media_type=file_obj.file_type,
        filename=file_obj.original_name,
    )
