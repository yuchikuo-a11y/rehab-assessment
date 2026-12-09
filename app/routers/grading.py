"""自動評分結果、AI 建議、老師覆核（僅限老師）。"""
import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import schemas
from app.config import settings
from app.database import SessionLocal, get_db
from app.models import (
    AI_DONE, AI_FAILED, AI_PENDING, ATTEMPT_FINISHED, SHORT_ANSWER, Answer, Attempt, Exam, utcnow,
)
from app.security import require_teacher
from app.services import ai_grader
from app.services.auto_grader import recompute_total
from app.services.timing import close_out_expired

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/grading", tags=["評分"], dependencies=[Depends(require_teacher)])


def run_ai_grading(answer_ids: list[int]) -> None:
    """背景工作：逐筆呼叫 AI，結果只寫入建議欄位。使用獨立的資料庫 session。"""
    if not answer_ids or not settings.ai_available:
        return
    db = SessionLocal()
    try:
        for answer_id in answer_ids:
            ans = db.get(Answer, answer_id)
            if ans is None or ans.reviewed_at is not None:
                continue
            eq = ans.exam_question
            text = ((ans.response or {}).get("text") or "").strip()
            try:
                suggestion = ai_grader.suggest_score(eq.snapshot, text, eq.points)
                ans.ai_suggested_score = suggestion.score
                matched = "、".join(suggestion.matched_points)
                ans.ai_rationale = suggestion.rationale + (f"\n涵蓋要點：{matched}" if matched else "")
                ans.ai_model = suggestion.model
                ans.ai_status = AI_DONE
            except ai_grader.AIGradingError as exc:
                ans.ai_status = AI_FAILED
                ans.ai_rationale = str(exc)
            except Exception:  # 背景工作不能讓例外中斷整批
                log.exception("AI grading crashed for answer %s", answer_id)
                ans.ai_status = AI_FAILED
                ans.ai_rationale = "AI 評分發生未預期錯誤"
            db.commit()
    finally:
        db.close()


def _load_exam(db: Session, exam_id: int) -> Exam:
    exam = db.get(Exam, exam_id)
    if not exam:
        raise HTTPException(404, "找不到考試")
    return exam


def _load_attempts(db: Session, exam_id: int) -> list[Attempt]:
    return db.scalars(
        select(Attempt).where(Attempt.exam_id == exam_id)
        .options(selectinload(Attempt.answers), selectinload(Attempt.student))
    ).all()


def sweep_exam(db: Session, exam: Exam, background: BackgroundTasks) -> list[Attempt]:
    attempts = _load_attempts(db, exam.id)
    ai_ids = close_out_expired(db, attempts, utcnow(), settings.submit_grace_seconds, settings.ai_available)
    db.commit()
    if ai_ids:
        background.add_task(run_ai_grading, ai_ids)
    return attempts


@router.get("/exams/{exam_id}/attempts")
def list_attempts(exam_id: int, background: BackgroundTasks, db: Session = Depends(get_db)):
    exam = _load_exam(db, exam_id)
    attempts = sweep_exam(db, exam, background)
    rows = []
    for a in sorted(attempts, key=lambda a: a.student.student_no):
        pending = sum(1 for ans in a.answers if ans.final_score is None)
        rows.append({
            "attempt_id": a.id,
            "student_no": a.student.student_no,
            "name": a.student.name,
            "status": a.status,
            "auto_submitted": a.auto_submitted,
            "started_at": a.started_at,
            "submitted_at": a.submitted_at,
            "total_score": a.total_score,
            "pending_review": pending if a.status in ATTEMPT_FINISHED else None,
        })
    return {"exam_id": exam.id, "title": exam.title, "attempts": rows}


@router.get("/exams/{exam_id}/review-queue")
def review_queue(exam_id: int, background: BackgroundTasks, db: Session = Depends(get_db)):
    """所有已交卷的簡答題，依題目分組，方便同一題連續覆核。"""
    exam = _load_exam(db, exam_id)
    attempts = sweep_exam(db, exam, background)
    finished = {a.id: a for a in attempts if a.status in ATTEMPT_FINISHED}
    eq_map = {eq.id: eq for eq in exam.questions if eq.snapshot["type"] == SHORT_ANSWER}
    groups = {eq_id: [] for eq_id in sorted(eq_map, key=lambda i: eq_map[i].position)}
    for a in finished.values():
        for ans in a.answers:
            if ans.exam_question_id in eq_map:
                groups[ans.exam_question_id].append({
                    "answer_id": ans.id,
                    "student_no": a.student.student_no,
                    "name": a.student.name,
                    "text": (ans.response or {}).get("text", ""),
                    "ai_status": ans.ai_status,
                    "ai_suggested_score": ans.ai_suggested_score,
                    "ai_rationale": ans.ai_rationale,
                    "final_score": ans.final_score,
                    "teacher_comment": ans.teacher_comment,
                    "reviewed": ans.reviewed_at is not None or ans.final_score is not None,
                })
    return {
        "ai_available": settings.ai_available,
        "questions": [
            {
                "exam_question_id": eq_id,
                "position": eq_map[eq_id].position,
                "points": eq_map[eq_id].points,
                "stem": eq_map[eq_id].snapshot["stem"],
                "rubric": eq_map[eq_id].snapshot.get("rubric", ""),
                "reference_answer": eq_map[eq_id].snapshot.get("reference_answer", ""),
                "answers": sorted(items, key=lambda x: x["student_no"]),
            }
            for eq_id, items in groups.items()
        ],
    }


@router.put("/answers/{answer_id}")
def review_answer(answer_id: int, body: schemas.ReviewIn, db: Session = Depends(get_db)):
    """老師定分。客觀題也可以人工調整（例如題目有爭議時送分）。"""
    ans = db.get(Answer, answer_id)
    if not ans:
        raise HTTPException(404, "找不到作答")
    if ans.attempt.status not in ATTEMPT_FINISHED:
        raise HTTPException(409, "學生尚未交卷")
    points = ans.exam_question.points
    if body.final_score > points:
        raise HTTPException(422, f"分數不可超過配分 {points:g}")
    ans.final_score = body.final_score
    ans.teacher_comment = body.teacher_comment
    ans.reviewed_at = utcnow()
    recompute_total(ans.attempt)
    db.commit()
    return {"answer_id": ans.id, "final_score": ans.final_score, "attempt_total": ans.attempt.total_score,
            "attempt_status": ans.attempt.status}


@router.post("/answers/{answer_id}/accept-ai")
def accept_ai(answer_id: int, db: Session = Depends(get_db)):
    """老師確認採用 AI 建議分數（仍需老師按下才生效）。"""
    ans = db.get(Answer, answer_id)
    if not ans or ans.ai_status != AI_DONE or ans.ai_suggested_score is None:
        raise HTTPException(409, "此題沒有可採用的 AI 建議")
    return review_answer(answer_id, schemas.ReviewIn(final_score=ans.ai_suggested_score,
                                                     teacher_comment=ans.teacher_comment), db)


@router.post("/exams/{exam_id}/run-ai")
def rerun_ai(exam_id: int, background: BackgroundTasks, db: Session = Depends(get_db)):
    """對尚未覆核、尚未有 AI 建議（或先前失敗）的簡答題執行 AI 評分。"""
    if not settings.ai_available:
        raise HTTPException(409, "AI 評分未啟用（請設定 AI_GRADING_ENABLED 與 ANTHROPIC_API_KEY）")
    exam = _load_exam(db, exam_id)
    sweep_exam(db, exam, background)
    targets = db.scalars(
        select(Answer).join(Attempt).where(
            Attempt.exam_id == exam_id,
            Attempt.status.in_(ATTEMPT_FINISHED),
            Answer.final_score.is_(None),
            (Answer.ai_status.is_(None)) | (Answer.ai_status == AI_FAILED),
        )
    ).all()
    ids = [a.id for a in targets if a.exam_question.snapshot["type"] == SHORT_ANSWER]
    for a in targets:
        if a.id in ids:
            a.ai_status = AI_PENDING
    db.commit()
    background.add_task(run_ai_grading, ids)
    return {"queued": len(ids)}


@router.get("/attempts/{attempt_id}")
def attempt_detail(attempt_id: int, db: Session = Depends(get_db)):
    a = db.get(Attempt, attempt_id)
    if not a:
        raise HTTPException(404, "找不到作答紀錄")
    by_eq = {ans.exam_question_id: ans for ans in a.answers}
    items = []
    for eq in a.exam.questions:
        ans = by_eq.get(eq.id)
        items.append({
            "position": eq.position,
            "points": eq.points,
            "snapshot": eq.snapshot,
            "answer_id": ans.id if ans else None,
            "response": ans.response if ans else None,
            "auto_score": ans.auto_score if ans else None,
            "ai_suggested_score": ans.ai_suggested_score if ans else None,
            "ai_rationale": ans.ai_rationale if ans else None,
            "final_score": ans.final_score if ans else None,
            "teacher_comment": ans.teacher_comment if ans else None,
        })
    return {
        "attempt_id": a.id, "student_no": a.student.student_no, "name": a.student.name,
        "status": a.status, "total_score": a.total_score, "items": items,
    }
