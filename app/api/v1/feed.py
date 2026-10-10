from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core.database import get_async_db, get_db
from app.crud import crud_feed
from app.schemas.feed import FeedCreate, FeedResponse, FeedUpdate, FeedDetailResponse, FeedShareRequest
from app.schemas.chat import MessageResponse
from app.api.dependencies import get_current_user, get_current_user_async
from app.models.user import User
from app.services.chat_event_broker import chat_event_broker
import json

router = APIRouter()


# ==========================================
# FEED_001
# 피드 등록
# ==========================================
@router.post(
    "",
    response_model=FeedResponse,
    status_code=status.HTTP_201_CREATED
)
def create_main_feed(
    feed_data: FeedCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return crud_feed.create_feed(
        db=db,
        feed_data=feed_data,
        user_id=current_user.id
    )


# ==========================================
# FEED_002
# 피드 전체 조회
# ==========================================
@router.get(
    "",
    response_model=List[FeedResponse]
)
def read_feed_list(
    db: Session = Depends(get_db)
):
    return crud_feed.get_feed_list(db)


# ==========================================
# FEED_003
# 피드 삭제
# ==========================================
@router.delete(
    "/{feed_id}",
    status_code=status.HTTP_204_NO_CONTENT
)
def remove_feed(
    feed_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    feed = crud_feed.delete_feed(
        db=db,
        feed_id=feed_id
    )

    if not feed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="피드를 찾을 수 없습니다."
        )

    return None


@router.put(
    "/{feed_id}",
    response_model=FeedResponse
)
def update_main_feed(
    feed_id: int,
    feed_data: FeedUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    feed = crud_feed.update_feed(
        db=db,
        feed_id=feed_id,
        feed_data=feed_data
    )

    if not feed:
        raise HTTPException(
            status_code=404,
            detail="피드를 찾을 수 없습니다."
        )

    return feed


@router.get(
    "/{feed_id}",
    response_model=FeedDetailResponse
)
def get_feed_detail(
    feed_id: int,
    db: Session = Depends(get_db)
):
    feed = crud_feed.get_feed_detail(
        db=db,
        feed_id=feed_id
    )

    if not feed:
        raise HTTPException(
            status_code=404,
            detail="피드를 찾을 수 없습니다."
        )

    return feed

# ==========================================
# [FEED_006] 피드를 채팅방에 공유
# ==========================================
@router.post(
    "/{feed_id}/share",
    summary="피드를 채팅방에 공유"
)
async def share_feed(
    feed_id: int,
    data: FeedShareRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_user_async)
):
    message, error = await db.run_sync(
        lambda sync_db: crud_feed.share_feed_to_chat(
            db=sync_db,
            feed_id=feed_id,
            room_id=data.room_id,
            user_id=current_user.id,
        )
    )

    # 피드 없음
    if error == "FEED_NOT_FOUND":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="피드를 찾을 수 없습니다."
        )

    # 채팅방 참여자가 아님
    if error == "NOT_PARTICIPANT":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="해당 채팅방의 참여자가 아닙니다."
        )
        
    # 메시지 생성 실패
    if error == "E2EE_CLIENT_ENCRYPTION_REQUIRED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": error,
                "message": "Encrypt the feed share payload on the client and send it as an E2EE message.",
            },
        )

    if message is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="피드 공유 메시지 생성에 실패했습니다."
        )

    # WebSocket 전송 데이터
    message_response = MessageResponse.model_validate(message)
    broadcast_data = {
        "type": "NEW_MESSAGE",
        "data": message_response.model_dump(mode="json"),
    }

    await chat_event_broker.publish(
        data.room_id,
        json.dumps(
            broadcast_data,
            ensure_ascii=False
        ),
    )

    return {
        "message": "피드가 채팅방에 공유되었습니다.",
        "message_id": message_response.id,
        "room_id": data.room_id,
        "file_id": message_response.file_id
    }
