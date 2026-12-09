"""客觀題比對、交卷流程、總分計算。"""
from datetime import datetime

from sqlalchemy.orm import Session

from app.models import (
    AI_PENDING, ATTEMPT_EXPIRED, ATTEMPT_GRADED, ATTEMPT_SUBMITTED, OBJECTIVE_TYPES, SHORT_ANSWER,
    Answer, Attempt,
)


def grade_objective(snapshot: dict, response: dict, points: float) -> tuple[float, bool]:
    """單選、是非、複選都採「全對才給分」：選取集合必須與正解集合完全相同。"""
    correct = {o["id"] for o in snapshot.get("options", []) if o["is_correct"]}
    selected = set(response.get("selected") or [])
    is_correct = bool(correct) and selected == correct
    return (points if is_correct else 0.0), is_correct


def recompute_total(attempt: Attempt) -> None:
    """所有題目都有最終分數才寫入總分並標記為已評分；否則總分保持空白。"""
    if attempt.status not in (ATTEMPT_SUBMITTED, ATTEMPT_EXPIRED, ATTEMPT_GRADED):
        return
    expected = len(attempt.exam.questions)
    scores = [a.final_score for a in attempt.answers]
    if len(scores) == expected and all(s is not None for s in scores):
        attempt.total_score = round(sum(scores), 2)
        attempt.status = ATTEMPT_GRADED
    else:
        attempt.total_score = None
        if attempt.status == ATTEMPT_GRADED:
            attempt.status = ATTEMPT_SUBMITTED


def finalize_attempt(db: Session, attempt: Attempt, now: datetime, *, expired: bool, ai_available: bool) -> list[int]:
    """交卷：補齊未作答題目、評客觀題、標記待 AI 評分的簡答。回傳需要 AI 評分的 answer id。"""
    attempt.status = ATTEMPT_EXPIRED if expired else ATTEMPT_SUBMITTED
    attempt.auto_submitted = expired
    attempt.submitted_at = min(now, attempt.deadline_at) if expired else now

    by_eq = {a.exam_question_id: a for a in attempt.answers}
    needs_ai: list[Answer] = []
    for eq in attempt.exam.questions:
        ans = by_eq.get(eq.id)
        if ans is None:
            ans = Answer(exam_question_id=eq.id, response={}, saved_at=now)
            attempt.answers.append(ans)
        qtype = eq.snapshot["type"]
        if qtype in OBJECTIVE_TYPES:
            score, ok = grade_objective(eq.snapshot, ans.response or {}, eq.points)
            ans.auto_score, ans.is_correct, ans.final_score = score, ok, score
        elif qtype == SHORT_ANSWER:
            text = ((ans.response or {}).get("text") or "").strip()
            if not text:
                # 未作答直接給 0 分，不需要 AI 或老師覆核
                ans.final_score, ans.is_correct = 0.0, False
                ans.teacher_comment = "未作答"
            elif ai_available:
                ans.ai_status = AI_PENDING
                needs_ai.append(ans)

    recompute_total(attempt)
    db.flush()
    return [a.id for a in needs_ai]
