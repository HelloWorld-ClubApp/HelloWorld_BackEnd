from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.crud import crud_chat


def get_chat_cloud_files_service(db: Session, room_id: int):
    files = crud_chat.get_chat_room_files(db=db, room_id=room_id)
    now = datetime.now(timezone.utc)
    result = []

    for file_obj in files:
        created_at = file_obj.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        expiration_date = created_at + timedelta(days=30)

        result.append(
            {
                "file_id": file_obj.id,
                "file_url": file_obj.file_url,
                "file_type": file_obj.file_type,
                "file_size": file_obj.file_size,
                "original_name": file_obj.original_name,
                "created_at": file_obj.created_at,
                "is_expired": now > expiration_date,
                "is_encrypted": file_obj.is_encrypted,
                "encryption_version": file_obj.encryption_version,
                "encryption_nonce": file_obj.encryption_nonce,
                "key_version": file_obj.key_version,
                "client_file_id": file_obj.client_file_id,
            }
        )

    return result
