"""作答時限與逾時處理。所有時間判斷都以伺服器時間為準。"""
from datetime import datetime, timedelta

from app.models import ATTEMPT_IN_PROGRESS, Attempt, Exam


def compute_deadline(exam: Exam, started_at: datetime) -> datetime:
    """截止時間 = min(開始作答 + 時限, 考試關閉時間)。"""
    return min(started_at + timedelta(minutes=exam.duration_minutes), exam.closes_at)


def is_open_for_start(exam: Exam, now: datetime) -> bool:
    return exam.opens_at <= now < exam.closes_at


def within_grace(attempt: Attempt, now: datetime, grace_seconds: int) -> bool:
    """截止後仍有緩衝時間，吸收按下送出到伺服器收到之間的網路延遲。"""
    return now <= attempt.deadline_at + timedelta(seconds=grace_seconds)


def should_auto_submit(attempt: Attempt, now: datetime, grace_seconds: int) -> bool:
    """作答中、且已超過截止時間加緩衝 → 應以最後儲存的答案自動交卷。"""
    return attempt.status == ATTEMPT_IN_PROGRESS and not within_grace(attempt, now, grace_seconds)


def remaining_seconds(attempt: Attempt, now: datetime) -> int:
    return max(0, int((attempt.deadline_at - now).total_seconds()))


def close_out_expired(db, attempts: list[Attempt], now: datetime, grace_seconds: int, ai_available: bool) -> list[int]:
    """把逾時未交的作答以最後儲存的答案自動交卷。回傳需要 AI 評分的 answer id。

    沒有排程器：在學生或老師讀取作答紀錄時檢查（lazy expiry），結果與即時處理相同。
    """
    from app.services.auto_grader import finalize_attempt  # 避免循環匯入

    ai_ids: list[int] = []
    for attempt in attempts:
        if should_auto_submit(attempt, now, grace_seconds):
            ai_ids += finalize_attempt(db, attempt, now, expired=True, ai_available=ai_available)
    return ai_ids
