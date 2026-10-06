from enum import Enum


class ChatRoomType(str, Enum):
    PRIVATE = "PRIVATE"
    GROUP = "GROUP"
