# FastAPI 애플리케이션 진입점 (설정 로드, 라우터 등록)
# 작성자 : 엄인섭
from app.api.v1 import comments, ideas
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from contextlib import asynccontextmanager
from app.core.database import async_engine, engine, Base, SessionLocal
from app.core.file_paths import UPLOAD_DIR, ensure_upload_dir
from app.services.chat_event_broker import chat_event_broker
from app.core.database import close_database_connections

# ==========================================
# 1. 모델 임포트 (DB 테이블 생성용)
# 참조되는 테이블(부모)이 먼저 임포트 되어야 합니다.
# ==========================================
from app.models.file import File 
from app.models.user import User, Role, Permission, RolePermission, EmailVerification
from app.models.chat import ChatRoom, ChatRoomKeyEnvelope, Message, UserDeviceKey
from app.models.contest import Host, Category, Contest, ContestCategory
from app.models.post import Post, PostFile, PostReadLog, Like, Comment
from app.models.schedule import Schedule, Idea
from app.core.enum.user import RoleName
# ==========================================
# 라우터(API) 임포트
# ==========================================
from app.api.v1 import auth, chat_e2ee, home, schedules, posts, users, likes, chats, files, feed

def init_seed_data():
    """서버 시작 시 필수 기초 데이터(Seed Data)를 DB에 넣는 함수"""
    db = SessionLocal()
    try:
        # 우리가 정의한 동아리 필수 역할 목록
        required_roles = [role.value for role in RoleName]
        
        added_new_role = False
        for role_name in required_roles:
            # 해당 이름의 권한이 DB에 없으면 추가
            existing_role = db.query(Role).filter(Role.role_name == role_name).first()
            if not existing_role:
                db.add(Role(role_name=role_name))
                added_new_role = True
                
        if added_new_role:
            db.commit()
            print("기초 데이터(권한: 일반회원, 회장, 부회장, 총무)가 성공적으로 동기화되었습니다.")
        else:
            print("기초 데이터(권한)가 이미 설정되어 있습니다.")
            
    except Exception as e:
        print(f"기초 데이터 생성 중 오류 발생: {e}")
    finally:
        db.close()

# ==========================================
# Lifespan 설정 (서버 시작/종료 이벤트)
# ==========================================
@asynccontextmanager
async def lifespan(app: FastAPI):
    await run_in_threadpool(Base.metadata.create_all, bind=engine)
    await run_in_threadpool(init_seed_data)
    await chat_event_broker.start()
    print("데이터베이스 테이블 초기화를 완료했습니다.")
    try:
        yield
    finally:
        await chat_event_broker.stop()
        await close_database_connections()

# ==========================================
# FastAPI 앱 생성
# ==========================================
app = FastAPI(lifespan=lifespan)

ensure_upload_dir()
app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 개발 단계에서는 모든 도메인 허용 (나중에는 프론트엔드 URL만 지정)
    allow_credentials=True,
    allow_methods=["*"],  # GET, POST, PUT, DELETE 등 모든 메서드 허용
    allow_headers=["*"],  # Authorization 등 모든 헤더 허용
)

# ==========================================
# 라우터 등록 (반드시 app 생성 이후에 위치해야 함!)
# ==========================================
app.include_router(auth.router, prefix="/api/v1/auth", tags=["Auth"])
app.include_router(home.router, prefix="/api/v1/home", tags=["Home"])
app.include_router(schedules.router, prefix="/api/v1/schedules", tags=["Schedules"])
app.include_router(comments.router, prefix="/api/v1/comments", tags=["Comments"])
app.include_router(posts.router, prefix="/api/v1/posts", tags=["Posts"])
app.include_router(users.router, prefix="/api/v1/users", tags=["Users"])
app.include_router(likes.router, prefix="/api/v1/posts", tags=["Likes"])
app.include_router(chats.router, prefix="/api/v1/chats", tags=["Chats"])
app.include_router(chat_e2ee.router, prefix="/api/v1/chats", tags=["Chat E2EE"])
app.include_router(files.router, prefix="/api/v1/files", tags=["Files"])
# [MY_003] 아이디어 노트 게시판 라우터 추가 (작성자: 천석훈, 김세연, 문호성, 강기민)
app.include_router(ideas.router, prefix="/api/v1/ideas", tags=["Ideas"])
app.include_router(feed.router, prefix="/api/v1/feed", tags=["Feed"])
