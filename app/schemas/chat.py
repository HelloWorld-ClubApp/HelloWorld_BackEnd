from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field

from app.core.enum.chat import ChatRoomType


class ChatRoomCreate(BaseModel):
    user_ids: List[int] = Field(
        ...,
        min_length=1,
        max_length=49,
        description="초대할 사용자 ID 목록. 요청자는 서버에서 자동 추가됩니다.",
    )
    title: str = Field(..., min_length=1, max_length=100, description="채팅방 제목")


class ChatParticipantAddRequest(BaseModel):
    user_ids: List[int] = Field(..., min_length=1, max_length=49)


class ChatRoomUpdate(BaseModel):
    title: str = Field(..., min_length=1, max_length=100)


class ChatNoticeUpdate(BaseModel):
    notice: Optional[str] = Field(None, max_length=2000)


class MessageCreate(BaseModel):
    content: str = Field(..., min_length=1, max_length=10000)
    file_id: Optional[int] = Field(None, description="첨부된 파일 ID")


class ChatReadRequest(BaseModel):
    last_read_message_id: int = Field(..., gt=0)


class MessageUnreadCount(BaseModel):
    message_id: int
    unread_count: int


class ChatReadResponse(BaseModel):
    room_id: int
    user_id: int
    last_read_message_id: int
    messages: List[MessageUnreadCount]


class ChatRoomResponse(BaseModel):
    id: int
    title: str
    owner_id: Optional[int] = None
    room_type: ChatRoomType
    participant_count: int = 0
    notice: Optional[str] = None
    last_message: Optional[str] = None
    last_message_time: Optional[datetime] = None
    unread_count: int = 0
    created_at: datetime
    updated_at: datetime


class ChatParticipantResponse(BaseModel):
    user_id: int
    name: str
    is_owner: bool
    joined_at: datetime


class MessageResponse(BaseModel):
    id: int
    room_id: int
    user_id: int
    content: str
    file_id: Optional[int] = None
    unread_count: int = 0
    created_at: datetime


class ChatCloudFileResponse(BaseModel):
    file_id: int
    file_url: str
    file_type: str
    file_size: int
    original_name: str
    created_at: datetime
    is_expired: bool
