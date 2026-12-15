# HelloWorld · 동아리 운영과 커뮤니티

동아리 발표일은 공지에, 리허설은 개인 일정에 등록합니다. 회원은 달력 한 곳에서 두 일정을 확인하고, 발표 자료가 올라온 피드를 채팅방에 공유할 수 있습니다.

이 저장소는 HelloWorld 팀의 **Python · FastAPI 백엔드**입니다. 게시판과 마이페이지, 일정, 채팅이 회원 정보와 첨부 파일을 어떻게 공유하는지 다룹니다.

[실행 화면](#일정-api-실행-화면) · [로컬 실행](#로컬-실행) · [채팅 API](docs/chat-api.md) · [문제 해결](TROUBLESHOOTING.md)

## 공지를 올리고 함께 준비하기

### 01　가입 신청부터 게시판까지

계정을 만들면 동아리 가입 신청은 `PENDING` 상태입니다. 회장·부회장·총무가 신청을 검토합니다. 승인 대기 중이거나 거절된 계정으로 로그인하면 서버는 403을 반환합니다.

게시판을 맡은 팀원들은 공지·일반·질문 게시판의 글 목록과 작성·수정·삭제, 댓글을 구현했습니다. [EddieEom](https://github.com/EddieEom)이 설계한 공통 회원·게시글 모델에 이 기능들을 연결하면서, 글 상세 화면에서 작성자 여부와 좋아요 상태, 댓글을 함께 읽을 수 있도록 응답을 맞췄습니다. 동아리 활동 게시글에는 행사 날짜도 따로 기록합니다.

[가입 처리](app/services/auth_service.py) · [신청 관리](app/api/v1/users.py) · [게시판](app/api/v1/posts.py) · [댓글](app/api/v1/comments.py)

### 02　공지와 내 일정이 한 날짜에 겹칠 때

운영진이 시작과 종료 시간을 입력한 공지는 달력에 `NOTICE`로 표시됩니다. 회원이 직접 등록한 일정은 본인에게만 `PERSONAL`로 보입니다. 게시글을 별도 일정으로 복사하지 않고 [조회 시 두 결과를 합칩니다](app/crud/crud_schedule.py).

| 조회 | 공지 | 개인 일정 |
| --- | --- | --- |
| 월별 | 해당 월에 시작한 공지 | 해당 월에 시작한 내 일정 |
| 일별 | 시작일부터 종료일까지 선택한 날짜를 포함하는 공지 | 선택한 날짜에 시작한 내 일정 |

### 03　피드에서 채팅으로, 채팅에서 보관함으로

피드를 채팅방에 공유하면 참여자에게 실시간 이벤트가 전달됩니다. 채팅방에서는 지난 메시지를 조회하고 읽음 상태를 갱신하거나 방을 상단에 고정할 수 있습니다.

마이페이지를 맡은 팀원들은 프로필 편집, 아이디어 노트, 채팅 파일 보관함을 만들었습니다. 이 작업을 공통 사용자·파일 API와 연결해 프로필은 회원 정보에, 공유 파일은 해당 방의 메시지에 연결했습니다. [보관함](app/services/chat_service.py)의 `is_expired`는 생성 후 30일 경과 여부를 나타냅니다. 이 조회 작업에서 파일을 삭제하지는 않습니다.

[피드 공유](app/api/v1/feed.py) · [채팅](app/api/v1/chats.py) · [아이디어 노트](app/api/v1/ideas.py) · [기여 기록](https://github.com/HelloWorld-ClubApp/HelloWorld_BackEnd/graphs/contributors)

## 일정 API 실행 화면

![Swagger UI에서 본 일정 등록·조회·수정·삭제 경로](https://raw.githubusercontent.com/EddieEom/EddieEom/ec4ac008002f3d813478e29979cb9cafad6cbea1/assets/screenshots/club-schedules.png)

로컬 PostgreSQL에 테스트 계정을 생성하고 DB에서 승인 상태를 설정했습니다. 로그인 후 아래 일정을 등록해 **201**을 받고 일별 조회에서 **200**과 같은 제목·시간을 확인했습니다. 운영진의 승인 API는 이 예시에서 실행하지 않았습니다.

`POST /api/v1/schedules` · 인증 헤더로 `Authorization: Bearer <access_token>`을 사용합니다.

```json
{
  "title": "동아리 발표 준비",
  "content": "프로젝트 시연 순서 점검",
  "start_date": "2026-12-16T16:00:00",
  "end_date": "2026-12-16T17:00:00"
}
```

`GET /api/v1/schedules/daily?target_date=2026-12-16`

![개인 일정 한 건을 반환한 실제 Swagger 응답](https://raw.githubusercontent.com/EddieEom/EddieEom/ec4ac008002f3d813478e29979cb9cafad6cbea1/assets/screenshots/club-daily.png)

## 서버 구성

| 영역 | 구현과 운영 조건 |
| --- | --- |
| 요청과 저장 | [FastAPI 라우터](app/main.py)에서 요청을 받고, 서비스와 CRUD 모듈에서 SQLAlchemy로 PostgreSQL에 접근합니다. 기본 경로는 `/api/v1`입니다. |
| 인증 | 학번과 비밀번호로 로그인한 뒤 JWT를 사용합니다. 비밀번호 재설정에는 이메일 인증이 필요합니다. |
| 채팅 | [비동기 세션과 이벤트 전달](docs/chat-async-runtime.md)을 사용합니다. 단일 프로세스에서는 메모리로 전달하며 여러 인스턴스 사이에는 Redis Pub/Sub이 필요합니다. |
| 암호화 채팅 | 기기 키 등록과 방별 키 전달은 [전용 라우터](app/api/v1/chat_e2ee.py)에서 처리합니다. 클라이언트의 역할과 메시지 형식은 [채팅 규격](docs/chat-api.md)에 정리했습니다. |
| 첨부 파일 | [신규 업로드](app/services/storage_service.py)는 Supabase Storage의 S3 호환 API를 사용합니다. [다운로드](app/api/v1/files.py)는 원격 URL과 기존 로컬 파일 경로를 구분합니다. |
| 홈과 공모전 | [수집 스크립트](scripts/crawl_and_save.py)가 Linkareer에서 공모전을 가져와 중복을 확인하고 데이터를 정리합니다. 홈 API는 저장된 정보를 조회합니다. |

## 로컬 실행

### 1. 환경 준비

```bash
git clone https://github.com/HelloWorld-ClubApp/HelloWorld_BackEnd.git
cd HelloWorld_BackEnd
python -m venv .venv
```

macOS·Linux에서는 `source .venv/bin/activate`, Windows PowerShell에서는 `.\.venv\Scripts\Activate.ps1`로 활성화한 뒤 `python -m pip install -r requirements.txt`를 실행합니다.

### 2. 새 개발 DB 연결

비어 있는 PostgreSQL 데이터베이스를 만들고 루트의 `.env`에 [필수 설정](app/core/config.py)을 입력합니다. 예시 값을 로컬 값으로 바꾸고 비밀 값은 커밋하지 않습니다.

```dotenv
DATABASE_URL=postgresql://USER:PASSWORD@127.0.0.1:5432/helloworld
SECRET_KEY=REPLACE_WITH_RANDOM_SECRET
EMAIL_USER=YOUR_SMTP_USER
EMAIL_PASSWORD=YOUR_APP_PASSWORD
EMAIL_FROM=YOUR_SENDER_ADDRESS
```

**신규 DB**에서는 서버 시작 시 [테이블과 기본 역할](app/main.py)을 생성합니다. [첫 마이그레이션](alembic/versions/2031dccd7cbd_clean_init.py)은 이미 존재하는 `users`와 `posts`에 열을 추가하므로 빈 DB에서 바로 실행할 수 없습니다. 기존 DB는 현재 리비전과 스키마를 먼저 대조하고 [배포 문서](docs/supabase-deployment.md)를 참고하세요.

### 3. 서버 실행과 첫 요청

```bash
python -m uvicorn app.main:app --reload
```

[Swagger UI](http://127.0.0.1:8000/docs) 또는 [ReDoc](http://127.0.0.1:8000/redoc)에서 요청 형식을 확인합니다.

1. `POST /api/v1/auth/signup`으로 가입합니다. 기본 역할 생성만으로 첫 계정에 운영진 권한이 생기지는 않습니다.
2. 승인 권한이 있는 계정으로 `POST /api/v1/users/join-requests/{user_id}/approve`를 호출합니다. 새 DB라면 운영진 계정 준비가 필요합니다.
3. `POST /api/v1/auth/login`에서 받은 토큰으로 위 일정 예시를 실행합니다.

<details>
<summary>파일 업로드 · 다중 서버 · 공모전 수집 설정</summary>

- 파일 업로드에는 `SUPABASE_S3_ENDPOINT`, `SUPABASE_S3_ACCESS_KEY_ID`, `SUPABASE_S3_SECRET_ACCESS_KEY`와 공개 URL용 `SUPABASE_URL` 또는 `SUPABASE_STORAGE_PUBLIC_BASE_URL`이 필요합니다. 버킷과 리전은 `SUPABASE_STORAGE_BUCKET`, `SUPABASE_S3_REGION`으로 지정합니다.
- 여러 서버에서 채팅 이벤트를 공유할 때는 모든 인스턴스에 동일한 `REDIS_URL`과 `CHAT_REDIS_CHANNEL`을 설정합니다.
- 공모전 갱신은 루트에서 `python -m scripts.crawl_and_save`로 별도 실행합니다. 대상 DB와 만료 데이터 정리 조건을 먼저 확인하세요.

</details>
