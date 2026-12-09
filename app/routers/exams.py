"""組卷（老師）與施測（學生）。"""
import random

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app import schemas
from app.config import settings
from app.database import get_db
from app.models import (
    ATTEMPT_FINISHED, ATTEMPT_GRADED, ATTEMPT_IN_PROGRESS, EXAM_CLOSED, EXAM_DRAFT, EXAM_PUBLISHED,
    MULTIPLE, OBJECTIVE_TYPES, SHORT_ANSWER, Answer, Attempt, Exam, SchoolClass, Student, utcnow,
)
from app.routers.grading import run_ai_grading
from app.security import Principal, require_student, require_teacher
from app.services.auto_grader import finalize_attempt
from app.services.exam_builder import BuildError, build_exam_questions, personal_order, pick_questions
from app.services.timing import (
    close_out_expired, compute_deadline, is_open_for_start, remaining_seconds, within_grace,
)

teacher_router = APIRouter(prefix="/api/exams", tags=["組卷"], dependencies=[Depends(require_teacher)])
student_router = APIRouter(prefix="/api/student", tags=["施測"])


def _exam_out(exam: Exam) -> dict:
    data = schemas.ExamOut.model_validate(exam).model_dump()
    data["total_points"] = sum(eq.points for eq in exam.questions)
    data["question_count"] = len(exam.questions)
    return data


def _get_exam(db: Session, exam_id: int) -> Exam:
    exam = db.get(Exam, exam_id)
    if not exam:
        raise HTTPException(404, "找不到考試")
    return exam


# ======================= 老師：組卷與管理 =======================
@teacher_router.post("", status_code=201)
def create_exam(body: schemas.ExamIn, db: Session = Depends(get_db)):
    if not db.get(SchoolClass, body.class_id):
        raise HTTPException(404, "找不到班級")
    rng = random.Random(body.seed)
    rules = [r.model_dump() for r in body.rules]
    try:
        questions = pick_questions(db, rules, body.question_ids, rng)
    except BuildError as exc:
        raise HTTPException(422, str(exc))
    exam = Exam(
        title=body.title, class_id=body.class_id, duration_minutes=body.duration_minutes,
        opens_at=_naive_utc(body.opens_at), closes_at=_naive_utc(body.closes_at),
        shuffle_questions=body.shuffle_questions, shuffle_options=body.shuffle_options,
        build_rule={"rules": rules, "question_ids": body.question_ids, "seed": body.seed},
    )
    build_exam_questions(exam, questions)
    db.add(exam)
    db.commit()
    return get_exam(exam.id, db)


@teacher_router.get("")
def list_exams(class_id: int | None = None, db: Session = Depends(get_db)):
    stmt = select(Exam).options(selectinload(Exam.questions)).order_by(Exam.opens_at.desc())
    if class_id is not None:
        stmt = stmt.where(Exam.class_id == class_id)
    return [_exam_out(e) for e in db.scalars(stmt)]


@teacher_router.get("/{exam_id}")
def get_exam(exam_id: int, db: Session = Depends(get_db)):
    exam = _get_exam(db, exam_id)
    data = _exam_out(exam)
    data["questions"] = [schemas.ExamQuestionOut.model_validate(eq).model_dump() for eq in exam.questions]
    return data


@teacher_router.put("/{exam_id}/questions/{eq_id}/points")
def update_points(exam_id: int, eq_id: int, body: schemas.PointsUpdate, db: Session = Depends(get_db)):
    exam = _get_exam(db, exam_id)
    if exam.status != EXAM_DRAFT:
        raise HTTPException(409, "已發布的考試不能修改配分")
    eq = next((q for q in exam.questions if q.id == eq_id), None)
    if not eq:
        raise HTTPException(404, "找不到題目")
    eq.points = body.points
    db.commit()
    return _exam_out(exam)


@teacher_router.post("/{exam_id}/publish")
def publish_exam(exam_id: int, db: Session = Depends(get_db)):
    exam = _get_exam(db, exam_id)
    if exam.status != EXAM_DRAFT:
        raise HTTPException(409, "只有草稿可以發布")
    if exam.closes_at <= utcnow():
        raise HTTPException(409, "結束時間已過，請重新設定")
    exam.status = EXAM_PUBLISHED
    db.commit()
    return _exam_out(exam)


@teacher_router.post("/{exam_id}/close")
def close_exam(exam_id: int, background: BackgroundTasks, db: Session = Depends(get_db)):
    """提前結束考試：仍在作答中的學生立即以已儲存的答案交卷。"""
    exam = _get_exam(db, exam_id)
    if exam.status != EXAM_PUBLISHED:
        raise HTTPException(409, "只有進行中的考試可以結束")
    now = utcnow()
    exam.status = EXAM_CLOSED
    if exam.closes_at > now:
        exam.closes_at = now
    ai_ids: list[int] = []
    for a in db.scalars(select(Attempt).where(Attempt.exam_id == exam.id, Attempt.status == ATTEMPT_IN_PROGRESS)):
        a.deadline_at = min(a.deadline_at, now)
        ai_ids += finalize_attempt(db, a, now, expired=True, ai_available=settings.ai_available)
    db.commit()
    background.add_task(run_ai_grading, ai_ids)
    return _exam_out(exam)


@teacher_router.delete("/{exam_id}", status_code=204)
def delete_exam(exam_id: int, db: Session = Depends(get_db)):
    exam = _get_exam(db, exam_id)
    if db.scalar(select(func.count()).where(Attempt.exam_id == exam_id)):
        raise HTTPException(409, "已有學生作答，不能刪除")
    db.delete(exam)
    db.commit()


def _naive_utc(dt):
    """前端送來帶時區的時間，轉成 UTC 後去掉時區再存。"""
    if dt.tzinfo is not None:
        from datetime import timezone
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


# ======================= 學生：施測 =======================
def _me(db: Session, p: Principal) -> Student:
    student = db.get(Student, p.id)
    if not student or not student.is_active:
        raise HTTPException(401, "請重新登入")
    return student


def _my_attempt(db: Session, attempt_id: int, student: Student, background: BackgroundTasks) -> Attempt:
    attempt = db.get(Attempt, attempt_id)
    if not attempt or attempt.student_id != student.id:
        raise HTTPException(404, "找不到作答紀錄")
    ai_ids = close_out_expired(db, [attempt], utcnow(), settings.submit_grace_seconds, settings.ai_available)
    if ai_ids:
        db.commit()
        background.add_task(run_ai_grading, ai_ids)
    return attempt


def _attempt_view(attempt: Attempt) -> dict:
    """學生看到的試卷：個人化順序，不含正解、評分要點、參考答案。"""
    now = utcnow()
    eq_map = {eq.id: eq for eq in attempt.exam.questions}
    saved = {a.exam_question_id: a.response for a in attempt.answers}
    order = attempt.question_order
    items = []
    for n, eq_id in enumerate(order["questions"], start=1):
        eq = eq_map[eq_id]
        opts = {o["id"]: o for o in eq.snapshot.get("options", [])}
        items.append({
            "exam_question_id": eq.id,
            "number": n,
            "type": eq.snapshot["type"],
            "stem": eq.snapshot["stem"],
            "points": eq.points,
            "options": [{"id": oid, "content": opts[oid]["content"]} for oid in order["options"].get(str(eq_id), [])],
            "response": saved.get(eq.id) or {},
        })
    return {
        "attempt_id": attempt.id,
        "exam_title": attempt.exam.title,
        "status": attempt.status,
        "auto_submitted": attempt.auto_submitted,
        "deadline_at": attempt.deadline_at.isoformat() + "Z",
        "remaining_seconds": remaining_seconds(attempt, now) if attempt.status == ATTEMPT_IN_PROGRESS else 0,
        "items": items if attempt.status == ATTEMPT_IN_PROGRESS else [],
        "total_score": attempt.total_score if attempt.status == ATTEMPT_GRADED else None,
    }


@student_router.get("/exams")
def my_exams(background: BackgroundTasks, p: Principal = Depends(require_student), db: Session = Depends(get_db)):
    student = _me(db, p)
    exams = db.scalars(
        select(Exam).where(Exam.class_id == student.class_id, Exam.status.in_([EXAM_PUBLISHED, EXAM_CLOSED]))
        .options(selectinload(Exam.questions)).order_by(Exam.opens_at.desc())
    ).all()
    attempts = {
        a.exam_id: a for a in db.scalars(select(Attempt).where(Attempt.student_id == student.id))
    }
    now = utcnow()
    ai_ids = close_out_expired(db, list(attempts.values()), now, settings.submit_grace_seconds, settings.ai_available)
    if ai_ids:
        db.commit()
        background.add_task(run_ai_grading, ai_ids)
    out = []
    for e in exams:
        a = attempts.get(e.id)
        out.append({
            "exam_id": e.id, "title": e.title, "duration_minutes": e.duration_minutes,
            "opens_at": e.opens_at.isoformat() + "Z", "closes_at": e.closes_at.isoformat() + "Z",
            "question_count": len(e.questions), "total_points": sum(q.points for q in e.questions),
            "can_start": e.status == EXAM_PUBLISHED and is_open_for_start(e, now) and a is None,
            "attempt_id": a.id if a else None,
            "attempt_status": a.status if a else None,
            "total_score": a.total_score if a and a.status == ATTEMPT_GRADED else None,
        })
    return out


@student_router.post("/exams/{exam_id}/start")
def start_exam(exam_id: int, background: BackgroundTasks, p: Principal = Depends(require_student),
               db: Session = Depends(get_db)):
    """開始作答；若已開始過則回傳原本的作答（剩餘時間不會重設）。"""
    student = _me(db, p)
    exam = _get_exam(db, exam_id)
    if exam.class_id != student.class_id or exam.status == EXAM_DRAFT:
        raise HTTPException(404, "找不到考試")
    existing = db.scalar(select(Attempt).where(Attempt.exam_id == exam_id, Attempt.student_id == student.id))
    if existing:
        return _attempt_view(_my_attempt(db, existing.id, student, background))
    now = utcnow()
    if exam.status != EXAM_PUBLISHED or not is_open_for_start(exam, now):
        raise HTTPException(409, "目前不在開放作答時間內")
    attempt = Attempt(
        exam_id=exam.id, student_id=student.id, started_at=now,
        deadline_at=compute_deadline(exam, now),
        question_order=personal_order(exam, random.Random()),
    )
    db.add(attempt)
    try:
        db.commit()
    except IntegrityError:  # 同一學生同時按兩次開始
        db.rollback()
        existing = db.scalar(select(Attempt).where(Attempt.exam_id == exam_id, Attempt.student_id == student.id))
        return _attempt_view(existing)
    return _attempt_view(attempt)


@student_router.get("/attempts/{attempt_id}")
def get_attempt(attempt_id: int, background: BackgroundTasks, p: Principal = Depends(require_student),
                db: Session = Depends(get_db)):
    return _attempt_view(_my_attempt(db, attempt_id, _me(db, p), background))


@student_router.put("/attempts/{attempt_id}/answers")
def save_answer(attempt_id: int, body: schemas.SaveAnswer, background: BackgroundTasks,
                p: Principal = Depends(require_student), db: Session = Depends(get_db)):
    attempt = _my_attempt(db, attempt_id, _me(db, p), background)
    now = utcnow()
    if attempt.status != ATTEMPT_IN_PROGRESS or not within_grace(attempt, now, settings.submit_grace_seconds):
        raise HTTPException(409, "作答時間已結束，答案未儲存")
    eq = next((q for q in attempt.exam.questions if q.id == body.exam_question_id), None)
    if not eq:
        raise HTTPException(404, "題目不屬於此試卷")
    qtype = eq.snapshot["type"]
    if qtype in OBJECTIVE_TYPES:
        valid_ids = {o["id"] for o in eq.snapshot["options"]}
        selected = sorted(set(body.selected or []))
        if not set(selected) <= valid_ids:
            raise HTTPException(422, "選項不屬於此題")
        if qtype != MULTIPLE and len(selected) > 1:
            raise HTTPException(422, "此題只能選一個答案")
        response = {"selected": selected}
    elif qtype == SHORT_ANSWER:
        response = {"text": body.text or ""}
    else:
        raise HTTPException(422, "未知題型")

    ans = next((a for a in attempt.answers if a.exam_question_id == eq.id), None)
    if ans is None:
        attempt.answers.append(Answer(exam_question_id=eq.id, response=response, saved_at=now))
    else:
        ans.response, ans.saved_at = response, now
    db.commit()
    return {"saved_at": now.isoformat() + "Z", "remaining_seconds": remaining_seconds(attempt, now)}


@student_router.post("/attempts/{attempt_id}/submit")
def submit_attempt(attempt_id: int, background: BackgroundTasks, p: Principal = Depends(require_student),
                   db: Session = Depends(get_db)):
    """交卷。重複送出不會出錯，回傳目前狀態。"""
    attempt = _my_attempt(db, attempt_id, _me(db, p), background)
    if attempt.status in ATTEMPT_FINISHED:
        return {"status": attempt.status, "total_score": attempt.total_score if attempt.status == ATTEMPT_GRADED else None}
    now = utcnow()
    ai_ids = finalize_attempt(db, attempt, now, expired=False, ai_available=settings.ai_available)
    db.commit()
    background.add_task(run_ai_grading, ai_ids)
    return {"status": attempt.status, "total_score": attempt.total_score if attempt.status == ATTEMPT_GRADED else None}
