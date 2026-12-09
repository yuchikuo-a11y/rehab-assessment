"""班級與個人成績統計（僅限老師）。"""
import csv
import io

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import ATTEMPT_GRADED, Attempt, Exam, Student
from app.routers.grading import sweep_exam
from app.security import require_teacher
from app.services.statistics import exam_statistics

router = APIRouter(prefix="/api/stats", tags=["統計"], dependencies=[Depends(require_teacher)])

STATUS_LABEL = {"in_progress": "作答中", "submitted": "待覆核", "expired": "待覆核", "graded": "已評分"}


def _exam(db: Session, exam_id: int) -> Exam:
    exam = db.get(Exam, exam_id)
    if not exam:
        raise HTTPException(404, "找不到考試")
    return exam


@router.get("/exams/{exam_id}")
def exam_stats(exam_id: int, background: BackgroundTasks, db: Session = Depends(get_db)):
    exam = _exam(db, exam_id)
    attempts = sweep_exam(db, exam, background)
    data = exam_statistics(exam, attempts)
    enrolled = db.scalars(select(Student).where(Student.class_id == exam.class_id, Student.is_active.is_(True))).all()
    attempted = {a.student_id for a in attempts}
    data["absent"] = [{"student_no": s.student_no, "name": s.name} for s in enrolled if s.id not in attempted]
    return data


@router.get("/exams/{exam_id}/export.csv")
def export_scores(exam_id: int, background: BackgroundTasks, db: Session = Depends(get_db)):
    exam = _exam(db, exam_id)
    attempts = {a.student_id: a for a in sweep_exam(db, exam, background)}
    students = db.scalars(select(Student).where(Student.class_id == exam.class_id).order_by(Student.student_no)).all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["學號", "姓名", "狀態", "總分", "滿分"] + [f"第{eq.position}題" for eq in exam.questions])
    total = sum(eq.points for eq in exam.questions)
    for s in students:
        a = attempts.get(s.id)
        if a is None:
            if s.is_active:
                w.writerow([s.student_no, s.name, "缺考", "", total])
            continue
        scores = {ans.exam_question_id: ans.final_score for ans in a.answers}
        w.writerow(
            [s.student_no, s.name, STATUS_LABEL.get(a.status, a.status) + ("（逾時自動交卷）" if a.auto_submitted else ""),
             a.total_score if a.total_score is not None else "", total]
            + ["" if scores.get(eq.id) is None else scores[eq.id] for eq in exam.questions]
        )
    return Response(
        content="﻿" + buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="exam_{exam_id}_scores.csv"'},
    )


@router.get("/students/{student_id}")
def student_history(student_id: int, db: Session = Depends(get_db)):
    student = db.get(Student, student_id)
    if not student:
        raise HTTPException(404, "找不到學生")
    attempts = db.scalars(select(Attempt).where(Attempt.student_id == student_id)).all()
    history = []
    for a in sorted(attempts, key=lambda a: a.started_at):
        total = sum(eq.points for eq in a.exam.questions)
        history.append({
            "exam_id": a.exam_id, "title": a.exam.title, "date": a.started_at,
            "status": a.status,
            "score": a.total_score if a.status == ATTEMPT_GRADED else None,
            "total_points": total,
            "percent": round(a.total_score / total * 100, 1) if a.status == ATTEMPT_GRADED and total else None,
        })
    return {"student_no": student.student_no, "name": student.name, "history": history}
