"""FastAPI 入口：建立資料表、初始老師帳號，掛載路由與靜態網頁。"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from app.config import BASE_DIR, settings
from app.database import Base, SessionLocal, engine
from app.models import Teacher
from app.routers import auth, exams, grading, questions, stats, students
from app.security import hash_secret

log = logging.getLogger("uvicorn.error")
STATIC_DIR = BASE_DIR / "static"


def init_db() -> None:
    if settings.database_url.startswith("sqlite:///"):
        (BASE_DIR / "data").mkdir(exist_ok=True)
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        if db.scalar(select(Teacher).limit(1)) is None:
            if not settings.initial_teacher_password:
                log.warning("尚無老師帳號：請在 .env 設定 INITIAL_TEACHER_PASSWORD 後重新啟動")
                return
            db.add(Teacher(username=settings.initial_teacher_username,
                           password_hash=hash_secret(settings.initial_teacher_password)))
            db.commit()
            log.info("已建立老師帳號：%s", settings.initial_teacher_username)
    if settings.secret_key in ("", "change-me", "dev-only-insecure-key"):
        log.warning("SECRET_KEY 仍是預設值，正式使用前請在 .env 修改")
    log.info("AI 建議評分：%s", "已啟用" if settings.ai_available else "未啟用")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="傳統整復士評量系統", lifespan=lifespan)

for r in (auth.router, questions.router, students.router, exams.teacher_router,
          exams.student_router, grading.router, stats.router):
    app.include_router(r)


@app.get("/api/health")
def health():
    return {"ok": True, "ai_available": settings.ai_available}


@app.get("/", include_in_schema=False)
def teacher_page():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/exam", include_in_schema=False)
def student_page():
    return FileResponse(STATIC_DIR / "exam.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
