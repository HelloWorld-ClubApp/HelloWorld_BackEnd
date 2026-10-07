import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import cast
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.api.v1.files import download_file
from app.models.user import User


TEST_DB = cast(Session, object())


def user_record(user_id: int = 7) -> User:
    return cast(User, SimpleNamespace(id=user_id))


def file_record(*, chat_room_id=None, age_days: int = 0, is_encrypted: bool = False):
    return SimpleNamespace(
        id=10,
        file_url="https://storage.example.test/chat/file.bin",
        file_type="application/octet-stream",
        original_name="file.bin",
        chat_room_id=chat_room_id,
        is_encrypted=is_encrypted,
        created_at=datetime.now(timezone.utc) - timedelta(days=age_days),
    )


class FileDownloadAccessTests(unittest.TestCase):
    def test_general_file_remains_downloadable_without_login(self):
        with patch(
            "app.api.v1.files.crud_file.get_file_by_id",
            return_value=file_record(),
        ):
            response = download_file(file_id=10, db=TEST_DB, current_user=None)

        self.assertIsInstance(response, RedirectResponse)
        self.assertEqual(response.status_code, 307)

    def test_chat_file_requires_login(self):
        with patch(
            "app.api.v1.files.crud_file.get_file_by_id",
            return_value=file_record(chat_room_id=20),
        ):
            with self.assertRaises(HTTPException) as context:
                download_file(file_id=10, db=TEST_DB, current_user=None)

        self.assertEqual(context.exception.status_code, 401)

    def test_chat_file_rejects_non_participant(self):
        with (
            patch(
                "app.api.v1.files.crud_file.get_file_by_id",
                return_value=file_record(chat_room_id=20),
            ),
            patch("app.api.v1.files.crud_chat.is_participant", return_value=False),
        ):
            with self.assertRaises(HTTPException) as context:
                download_file(
                    file_id=10,
                    db=TEST_DB,
                    current_user=user_record(),
                )

        self.assertEqual(context.exception.status_code, 403)

    def test_chat_file_returns_gone_after_30_days(self):
        with (
            patch(
                "app.api.v1.files.crud_file.get_file_by_id",
                return_value=file_record(chat_room_id=20, age_days=31),
            ),
            patch("app.api.v1.files.crud_chat.is_participant", return_value=True),
        ):
            with self.assertRaises(HTTPException) as context:
                download_file(
                    file_id=10,
                    db=TEST_DB,
                    current_user=user_record(),
                )

        self.assertEqual(context.exception.status_code, 410)

    def test_e2ee_file_is_returned_without_decryption(self):
        encrypted_file = file_record(chat_room_id=20, is_encrypted=True)
        with (
            patch(
                "app.api.v1.files.crud_file.get_file_by_id",
                return_value=encrypted_file,
            ),
            patch("app.api.v1.files.crud_chat.is_participant", return_value=True),
        ):
            response = download_file(
                file_id=10,
                db=TEST_DB,
                current_user=user_record(),
            )

        self.assertIsInstance(response, RedirectResponse)
        self.assertIn(encrypted_file.file_url, response.headers["location"])


if __name__ == "__main__":
    unittest.main()
