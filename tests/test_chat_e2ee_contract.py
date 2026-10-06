import base64
import unittest
from uuid import uuid4

from pydantic import ValidationError

from app.schemas.chat import MessageCreate
from app.schemas.chat_e2ee import (
    DeviceKeyUpsert,
    RoomKeyEnvelopeInput,
    RoomKeyCommitRequest,
)


def encoded_bytes(size: int, value: int = 1) -> str:
    return base64.b64encode(bytes([value]) * size).decode("ascii")


class ChatE2EEContractTests(unittest.TestCase):
    def test_plaintext_message_remains_backward_compatible(self):
        message = MessageCreate(
            content="hello",
            file_id=None,
            ciphertext=None,
            nonce=None,
            key_version=None,
            client_message_id=None,
        )

        self.assertEqual(message.encryption_version, 0)
        self.assertIsNone(message.ciphertext)

    def test_plaintext_is_rejected_for_encrypted_message(self):
        with self.assertRaises(ValidationError):
            MessageCreate(
                content="must not be present",
                file_id=None,
                encryption_version=1,
                ciphertext=encoded_bytes(17),
                nonce=encoded_bytes(12),
                key_version=1,
                client_message_id=uuid4(),
            )

    def test_complete_encrypted_message_is_accepted(self):
        message_id = uuid4()
        message = MessageCreate(
            content=None,
            file_id=None,
            encryption_version=1,
            ciphertext=encoded_bytes(32),
            nonce=encoded_bytes(12),
            key_version=1,
            client_message_id=message_id,
        )

        self.assertIsNone(message.content)
        self.assertEqual(message.client_message_id, message_id)

    def test_x25519_public_key_must_be_32_bytes(self):
        DeviceKeyUpsert(public_key=encoded_bytes(32))

        with self.assertRaises(ValidationError):
            DeviceKeyUpsert(public_key=encoded_bytes(31))

    def test_room_key_commit_rejects_duplicate_device_keys(self):
        envelope = RoomKeyEnvelopeInput(
            recipient_device_key_id=10,
            encapsulated_key=encoded_bytes(32),
            encrypted_room_key=encoded_bytes(48),
        )
        with self.assertRaises(ValidationError):
            RoomKeyCommitRequest(
                protocol_version=1,
                key_version=1,
                envelopes=[envelope, envelope],
            )


if __name__ == "__main__":
    unittest.main()
