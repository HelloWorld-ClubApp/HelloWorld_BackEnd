from enum import Enum


class ChatRoomType(str, Enum):
    PRIVATE = "PRIVATE"
    GROUP = "GROUP"


class ChatEncryptionMode(str, Enum):
    PLAINTEXT = "PLAINTEXT"
    E2EE = "E2EE"


class ChatEncryptionState(str, Enum):
    DISABLED = "DISABLED"
    KEY_PENDING = "KEY_PENDING"
    ACTIVE = "ACTIVE"
    ROTATION_REQUIRED = "ROTATION_REQUIRED"


class E2EEAlgorithm(str, Enum):
    HPKE_X25519_HKDF_SHA256_AES256GCM = "HPKE_X25519_HKDF_SHA256_AES256GCM"
