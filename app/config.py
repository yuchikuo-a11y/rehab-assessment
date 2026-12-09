"""讀取設定。值來自環境變數，或專案根目錄的 .env 檔。"""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    database_url: str
    secret_key: str
    initial_teacher_username: str
    initial_teacher_password: str
    submit_grace_seconds: int
    token_ttl_hours: int
    login_max_failures: int
    login_lock_minutes: int
    login_failure_window_minutes: int
    ai_grading_enabled: bool
    anthropic_api_key: str
    ai_model: str

    @property
    def ai_available(self) -> bool:
        return self.ai_grading_enabled and bool(self.anthropic_api_key)


def load_settings() -> Settings:
    return Settings(
        database_url=os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'data' / 'assessment.db'}"),
        secret_key=os.getenv("SECRET_KEY", "dev-only-insecure-key"),
        initial_teacher_username=os.getenv("INITIAL_TEACHER_USERNAME", "teacher"),
        initial_teacher_password=os.getenv("INITIAL_TEACHER_PASSWORD", ""),
        submit_grace_seconds=int(os.getenv("SUBMIT_GRACE_SECONDS", "30")),
        token_ttl_hours=int(os.getenv("TOKEN_TTL_HOURS", "12")),
        login_max_failures=int(os.getenv("LOGIN_MAX_FAILURES", "5")),
        login_lock_minutes=int(os.getenv("LOGIN_LOCK_MINUTES", "5")),
        login_failure_window_minutes=int(os.getenv("LOGIN_FAILURE_WINDOW_MINUTES", "15")),
        ai_grading_enabled=_bool("AI_GRADING_ENABLED", True),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", ""),
        ai_model=os.getenv("AI_MODEL", "claude-opus-5-5"),
    )


settings = load_settings()
