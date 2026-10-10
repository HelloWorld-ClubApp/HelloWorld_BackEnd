# 공통 의존성 주입 (get_db, get_current_user, get_current_admin 등)
# 작성자 : 엄인섭 (2026-06-12)
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional
import jwt
from jwt.exceptions import InvalidTokenError
from app.core.database import SessionLocal, get_async_db
from app.core.config import settings
from app.crud import crud_user
from app.models.user import User
from app.core.enum.user import JOIN_APPROVER_ROLE_NAMES

# 토큰을 받을 API 주소 설정
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")
optional_oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl="/api/v1/auth/login",
    auto_error=False,
    scheme_name="OptionalBearer",
)


def get_user_from_access_token(db: Session, token: str) -> Optional[User]:
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=["HS256"])
        student_id: str | None = payload.get("sub")
        if student_id is None:
            return None
    except InvalidTokenError:
        return None

    user = crud_user.get_user_by_student_id(db, student_id=student_id)
    if user is None or user.is_deleted:
        return None
    return user

def get_db():
    """DB 세션을 생성하고 요청이 끝나면 닫아줍니다."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    """
    요청 헤더의 JWT 토큰을 해독하여 현재 로그인한 유저 객체를 반환합니다.
    어떤 API든 인자에 Depends(get_current_user)만 넣으면 로그인 검증이 끝납니다.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="인증 정보를 확인할 수 없거나 토큰이 만료되었습니다.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    
    user = get_user_from_access_token(db, token)
    if user is None:
        raise credentials_exception
        
    return user


async def get_current_user_async(
    token: str = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_async_db),
):
    user = await db.run_sync(lambda sync_db: get_user_from_access_token(sync_db, token))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="인증 정보를 확인할 수 없거나 토큰이 만료되었습니다.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def get_optional_current_user(
    token: Optional[str] = Depends(optional_oauth2_scheme),
    db: Session = Depends(get_db),
) -> Optional[User]:
    if token is None:
        return None
    return get_user_from_access_token(db, token)



def get_current_admin(current_user: User = Depends(get_current_user)):
    """
    get_current_user를 통해 로그인된 유저를 먼저 확인하고,
    그 유저의 역할(Role)이 '회장' 또는 '부회장'인지 검증합니다.
    """
    # User 모델에 role 관계가 설정되어 있다고 가정합니다.
    # 예: current_user.role.role_name
    if current_user.role_id not in [2, 3]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="권한이 없습니다. 회장 또는 부회장만 접근 가능합니다."
        )
    return current_user


def get_current_join_manager(current_user: User = Depends(get_current_user)):
    role_name = current_user.role.role_name if current_user.role else None
    if role_name not in JOIN_APPROVER_ROLE_NAMES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="가입 신청 관리는 회장, 부회장, 총무만 가능합니다."
        )
    return current_user
