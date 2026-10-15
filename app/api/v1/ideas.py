# ==========================================
# [MY_003] 아이디어 노트 게시판 API 라우터 (생성, 조회, 삭제)
# 작성자 : 천석훈, 김세연, 문호성, 강기민
# ==========================================

from typing import List
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

# 👇 내 프로젝트 환경에 맞게 DB 세션과 유저 인증 함수 경로를 맞춰야 함! (기존 라우터 파일 참고)
from app.api.dependencies import get_current_user
from app.core.database import get_db
from app.crud import crud_idea
from app.schemas.idea import IdeaCreate, IdeaResponse

router = APIRouter()

@router.post("/", response_model=IdeaResponse)
def create_user_idea(
    idea: IdeaCreate, 
    db: Session = Depends(get_db), 
    current_user = Depends(get_current_user)
):
    """아이디어 노트 작성"""
    return crud_idea.create_idea(db=db, idea=idea, user_id=current_user.id)

# 수정된 코드 (skip, limit 추가 및 CRUD로 전달)
@router.get("/", response_model=List[IdeaResponse])
def read_user_ideas(
    skip: int = 0,    #  프론트에서 "몇 개 건너뛸지" 받는 구멍 뚫기
    limit: int = 10,  #  프론트에서 "몇 개 가져올지" 받는 구멍 뚫기
    db: Session = Depends(get_db), 
    current_user = Depends(get_current_user)
):
    """아이디어 노트 목록 조회 (최신순)"""
    #  방금 수정한 CRUD 창고로 skip, limit 값까지 시원하게 던져주기!
    return crud_idea.get_ideas(db=db, user_id=current_user.id, skip=skip, limit=limit)

@router.delete("/{idea_id}")
def delete_user_idea(
    idea_id: int, 
    db: Session = Depends(get_db), 
    current_user = Depends(get_current_user)
):
    """아이디어 노트 삭제"""
    success = crud_idea.delete_idea(db=db, idea_id=idea_id, user_id=current_user.id)
    if not success:
        raise HTTPException(status_code=404, detail="아이디어를 찾을 수 없거나 삭제할 권한이 없습니다.")
    return {"message": "아이디어가 성공적으로 삭제되었습니다."}
